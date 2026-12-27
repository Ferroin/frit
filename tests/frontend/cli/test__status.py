# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for OSC 7501 status reports from the CLI.'''

import io

from typing import TYPE_CHECKING, Self
lazy import base64
lazy import re
lazy import sys
lazy import threading

import click
import pytest

lazy from click.testing import CliRunner

from frit.frontend.cli.util import CLIError, ExitStatus
lazy from frit.frontend.cli._status import STATUS_KEY, StatusReport, awaiting_input, get_status, start_status
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from typing import Final


#: Matches one OSC 7501 report, capturing its fields.
_REPORT: Final = r'\x1b\]7501;([^\x1b]*)\x1b\\'


class _Terminal(io.StringIO):
    '''A text stream that claims to be a terminal.'''
    __slots__ = ()

    def isatty(self: Self) -> bool:
        return True


def _reports(text: str) -> list[dict[str, str]]:
    '''Return the fields of each report in `text`, with text fields decoded.'''
    reports = []
    for body in re.findall(_REPORT, text):
        fields = dict(pair.split('=', 1) for pair in body.split(':'))
        for key in ('msg', 'title'):
            if key in fields:
                fields[key] = base64.b64decode(fields[key]).decode()
        reports.append(fields)
    return reports


def _terminal(monkeypatch: pytest.MonkeyPatch) -> _Terminal:
    '''Replace stderr with a stream that claims to be a terminal.

       This is done by the test itself, as output capturing replaces stderr again after fixtures are set up.'''
    stream = _Terminal()
    monkeypatch.setattr(sys, 'stderr', stream)
    return stream


@pytest.fixture(autouse=True)
def no_multiplexer(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep reports from being wrapped for a terminal multiplexer that the tests are run in.'''
    monkeypatch.delenv('TMUX', raising=False)
    monkeypatch.delenv('STY', raising=False)


def test_multiplexer_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Reports inside tmux MUST be wrapped so that tmux passes them to the terminal it runs in.'''
    monkeypatch.setenv('TMUX', '/tmp/tmux-0/default,1,0')
    terminal = _terminal(monkeypatch)
    StatusReport('frit rom info').finish(None)

    wrapped = re.findall(r'\x1bPtmux;((?:\x1b\x1b|[^\x1b])*)\x1b\\', terminal.getvalue())
    reports = _reports(''.join(wrapped).replace('\x1b\x1b', '\x1b'))
    assert [report['state'] for report in reports] == ['working', 'done']


def test_report_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Reports MUST name the application and title, and follow progress, prompts, and completion.'''
    terminal = _terminal(monkeypatch)
    status = StatusReport('frit rom info')
    status.progress(40)
    with status.waiting('question'):
        # Progress while waiting is only reported once the prompt is answered.
        status.progress(50)
    status.progress(None)
    status.finish(None)

    reports = _reports(terminal.getvalue())
    assert all(report['app'] == 'frit' and report['title'] == 'frit rom info' for report in reports)
    assert [(report['state'], report.get('progress'), report.get('kind')) for report in reports] == [
        ('working', None, None),
        ('working', '40', None),
        ('blocked', '40', 'question'),
        ('working', '50', None),
        ('working', None, None),
        ('done', None, None),
    ]


def test_nested_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Nested prompts MUST keep the command blocked until the outermost one ends.'''
    terminal = _terminal(monkeypatch)
    status = StatusReport('frit')
    with status.waiting('question'):
        with status.waiting('auth'):
            pass
        assert _reports(terminal.getvalue())[-1]['state'] == 'blocked'
    assert _reports(terminal.getvalue())[-1]['state'] == 'working'


@pytest.mark.parametrize(('exc', 'state', 'msg'), (
    (None, 'done', None),
    (click.exceptions.Exit(0), 'done', None),
    (click.exceptions.Exit(2), 'error', None),
    (SystemExit(0), 'done', None),
    (SystemExit(None), 'done', None),
    (SystemExit(1), 'error', None),
    (KeyboardInterrupt(), 'idle', None),
    (click.Abort(), 'idle', None),
    (click.UsageError('bad usage'), 'error', 'bad usage'),
    (CLIError('broken output', ExitStatus.BAD_ROM), 'error', 'broken output'),
    (ValueError('internal'), 'error', None),
))
def test_finish(exc: BaseException | None, state: str, msg: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Commands MUST be reported as done, failed, or idle according to how they ended.'''
    terminal = _terminal(monkeypatch)
    StatusReport('frit').finish(exc)
    report = _reports(terminal.getvalue())[-1]
    assert (report['state'], report.get('msg')) == (state, msg)


def test_start_status_requires_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Status MUST only be reported when stderr is a terminal.'''
    ctx = click.Context(click.Command('frit'))
    stream = io.StringIO()
    monkeypatch.setattr(sys, 'stderr', stream)
    assert start_status(ctx, 'frit') is None
    monkeypatch.setattr(sys, 'stderr', None)
    assert start_status(ctx, 'frit') is None
    assert STATUS_KEY not in ctx.meta
    assert stream.getvalue() == ''


def test_awaiting_input(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Prompts MUST report the invocation as blocked on a question, or on authentication for secrets.'''
    terminal = _terminal(monkeypatch)
    with awaiting_input():
        pass
    assert terminal.getvalue() == ''

    ctx = click.Context(click.Command('frit'))
    with ctx, click.Context(click.Command('sub'), parent=ctx):
        status = start_status(ctx, 'frit sub')
        assert get_status() is status
        with awaiting_input():
            pass
        with awaiting_input(secret=True):
            pass
    kinds = [report.get('kind') for report in _reports(terminal.getvalue()) if report['state'] == 'blocked']
    assert kinds == ['question', 'auth']


def test_concurrent_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Reports from several threads at once MUST NOT be interleaved or lost.'''
    terminal = _terminal(monkeypatch)
    status = StatusReport('frit')
    barrier = threading.Barrier(8)

    def work(offset: int) -> None:
        barrier.wait()
        for percent in range(offset, 100, 8):
            status.progress(percent)
            with status.waiting('question'):
                pass

    threads = [threading.Thread(target=work, args=(offset,)) for offset in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    text = terminal.getvalue()
    reports = _reports(text)
    assert re.sub(_REPORT, '', text) == ''
    assert {report['state'] for report in reports} == {'blocked', 'working'}
    assert reports[-1]['state'] == 'working'


@pytest.mark.parametrize(('arguments', 'states', 'title'), (
    (('features',), ['working', 'done'], 'frit features'),
    (('features', '--bogus'), ['working', 'error'], 'frit features'),
    (('--output-format', 'json', 'features'), [], None),
    (('version',), [], None),
    (('help',), [], None),
    (('features', '--help'), [], None),
    (('rom',), [], None),
    (('rom', 'fs', 'cat', 'missing.bin', 'fs0/FILE'), [], None),
    (('container', 'cat', 'missing.gz', '/game.bin'), [], None),
))
def test_cli_reports(arguments: tuple[str, ...], states: list[str], title: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Invoked commands MUST report their status for human output, unlike help, incomplete, and quiet commands.'''
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    result = CliRunner().invoke(CLI, arguments)
    reports = _reports(result.stderr)
    assert [report['state'] for report in reports] == states
    assert all(report['title'] == title for report in reports)


def test_cli_mcp_not_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The MCP server MUST NOT report its status with OSC 7501.'''
    from click.testing import _NamedTextIOWrapper

    from frit.frontend.mcp.cli import main as mcp_main

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    monkeypatch.setattr(mcp_main, 'callback', lambda **kwargs: None)
    result = CliRunner().invoke(CLI, ('mcp',))
    assert result.exit_code == 0, result.output
    assert _reports(result.stderr) == []
