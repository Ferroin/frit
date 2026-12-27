# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for patch application output safety.'''

from typing import TYPE_CHECKING
lazy import io

lazy from types import SimpleNamespace

import pytest

lazy from click.testing import CliRunner

from frit.core.file.patch import ApplyFailed, InvalidSource
lazy import frit.frontend.cli.patch.apply as apply_module
lazy import frit.frontend.cli.patch.util as patch_util

lazy from tests.frontend.cli.helpers import cli_error

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from frit.core.types.file import ROBinary, RWBinaryFile


@pytest.mark.parametrize('alias', (False, True))
def test_apply_preserves_existing(alias: bool, source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Application MUST reject both input aliases and unrelated existing outputs.'''
    output = source_file if alias else tmp_path / 'existing'
    output.write_bytes(b'abcdef')
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code != 0
    assert 'already exists' in cli_error(result)
    assert output.read_bytes() == source_file.read_bytes() == b'abcdef'


def test_apply_new_output(source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Successful application MUST publish complete data and preserve the input.'''
    output = tmp_path / 'output'
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == b'abXYef'
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))


@pytest.mark.parametrize('error', (InvalidSource, ApplyFailed))
def test_apply_failure_cleanup(
    error: type[InvalidSource | ApplyFailed], source_file: Path, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''An application failure MUST leave no destination or temporary output.'''
    def fail(source: ROBinary, target: RWBinaryFile) -> None:
        target.write(b'partial')
        raise error()

    monkeypatch.setattr(apply_module, 'get_patch', lambda *args: SimpleNamespace(apply=fail, size=7))
    output = tmp_path / 'output'
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code in (7, 8)
    assert not output.exists()
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))


@pytest.mark.parametrize('progress', (None, True, False))
@pytest.mark.parametrize('known', (False, True))
@pytest.mark.parametrize('terminal', (False, True))
def test_apply_progress(
    progress: bool | None, known: bool, terminal: bool, source_file: Path, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Application MUST show bytes written out of the precomputed total on a terminal, or as --progress/--no-progress select.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: terminal)
    # The assertions cover colored output, which NO_COLOR in the caller's environment disables.
    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    if known:
        def write(source: ROBinary, target: RWBinaryFile) -> None:
            target.write(b'1234567')

        monkeypatch.setattr(apply_module, 'get_patch', lambda *args: SimpleNamespace(apply=write, size=7))

    output = tmp_path / 'output'
    option = () if progress is None else ('--progress' if progress else '--no-progress',)
    result = CliRunner().invoke(apply_module.apply, (*option, str(source_file), str(ips_file), str(output)))
    assert result.exit_code == 0, result.output
    expected = '7/7 bytes' if known else '6/6 bytes'
    shown = terminal if progress is None else progress
    assert (expected in unstyle(result.stderr)) is shown
    assert ('Applying Patch' in result.stderr) is shown
    assert ('\x1b[3' in result.stderr) is (shown and terminal)


def test_apply_progress_unknown_total(source_file: Path, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Application MUST show progress without a total when the patched size cannot be determined.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    def write(source: ROBinary, target: RWBinaryFile) -> None:
        target.write(b'12345')

    unknown = SimpleNamespace(apply=write, size=None, with_source=lambda source: _Unsized())
    monkeypatch.setattr(apply_module, 'get_patch', lambda *args: unknown)

    output = tmp_path / 'output'
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(output)))
    assert result.exit_code == 0, result.output
    assert '5/? bytes' in unstyle(result.stderr)


class _Unsized:
    '''A patch attached to a source whose patched size is still unknown.'''
    __slots__ = ()
    size = None

    def __enter__(self: _Unsized) -> _Unsized:
        return self

    def __exit__(self: _Unsized, *args: object) -> None:
        pass


def test_counting_output() -> None:
    '''The counting output MUST report the size written, ignoring rewrites and following truncation.'''
    reports: list[int] = []
    buffer = io.BytesIO()
    output = patch_util.CountingOutput(buffer, reports.append)
    assert output.write(b'abcd') == 4
    buffer.seek(1)
    output.write(b'XY')
    buffer.seek(0, io.SEEK_END)
    output.write(b'ef')
    assert output.truncate(3) == 3
    assert output.tell == buffer.tell
    assert buffer.getvalue() == b'aXY'
    buffer.seek(1)
    assert output.truncate() == 1
    assert buffer.getvalue() == b'a'
    assert reports == [4, 6, 3, 1]


def test_apply_closes_command_owned_patch(source_file: Path, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.frontend.cli.patch import util

    original = util.load_patch
    opened = []

    def load(*args: Any, **kwargs: Any) -> Any:
        patch = original(*args, **kwargs)
        opened.append(patch)
        return patch

    monkeypatch.setattr(util, 'load_patch', load)
    result = CliRunner().invoke(apply_module.apply, (str(source_file), str(ips_file), str(tmp_path / 'output')))
    assert result.exit_code == 0, result.output
    assert len(opened) == 1 and opened[0].closed
