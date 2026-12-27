# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for patch creation and conversion output safety.'''

from typing import TYPE_CHECKING, cast
lazy from io import BytesIO
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile

import pytest

lazy from click.testing import CliRunner

lazy import frit.frontend.cli.patch.create as create_module

lazy from frit.core.file.patch import get_autopatches
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.file.patch.ups import UPSPatch
lazy from tests.frontend.cli.helpers import cli_error

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.types.file import RWBinaryFile


@pytest.mark.parametrize('mode', ('create', 'convert'))
@pytest.mark.parametrize('existing', (False, True))
def test_patch_output(
    mode: str, existing: bool, source_file: Path, ips_file: Path, tmp_path: Path,
) -> None:
    '''Creation and conversion MUST preserve existing outputs and publish valid new ones.'''
    output = source_file if existing else tmp_path / 'output.ips'
    target = tmp_path / 'target'
    target.write_bytes(b'abXYef')
    command = create_module.create if mode == 'create' else create_module.convert
    second = target if mode == 'create' else ips_file
    result = CliRunner().invoke(command, ('ips', str(source_file), str(second), str(output)))
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))
    if existing:
        assert result.exit_code != 0
        assert 'already exists' in cli_error(result)
    else:
        assert result.exit_code == 0, result.output
        destination = tmp_path / 'patched'
        with IPSPatch(output) as patch, destination.open('w+b') as stream:
            patch.apply(BytesIO(b'abcdef'), cast('RWBinaryFile', stream))
        assert destination.read_bytes() == b'abXYef'


def _create(tmp_path: Path, fmt: str, *flags: str) -> tuple[int, str, bytes | None]:
    source = tmp_path / 'source.bin'
    source.write_bytes(b'abcdef')
    target = tmp_path / 'target.bin'
    target.write_bytes(b'abXYef')
    output = tmp_path / f'out-{len(tuple(tmp_path.iterdir()))}'
    arguments = tuple(item for flag in flags for item in ('--flag', flag))
    result = CliRunner().invoke(create_module.create, (*arguments, fmt, str(source), str(target), str(output)))
    return result.exit_code, result.output, output.read_bytes() if output.exists() else None


@pytest.mark.parametrize(('fmt', 'extension'), (('ips', '.ips'), ('vcdiff', '.vcdiff')))
def test_create_in_directory(fmt: str, extension: str, source_file: Path, tmp_path: Path) -> None:
    '''In a directory, the patch MUST be named after the original file, so that it is found as a softpatch for it.'''
    target = tmp_path / 'target.other'
    target.write_bytes(b'abXYef')
    result = CliRunner().invoke(create_module.create, (fmt, str(source_file), str(target), str(source_file.parent)))
    assert result.exit_code == 0, result.output
    output = source_file.with_suffix(extension)
    assert output.is_file()
    if fmt == 'ips':
        assert get_autopatches(source_file) == (output,)
    result = CliRunner().invoke(create_module.create, (fmt, str(source_file), str(target), str(source_file.parent)))
    assert result.exit_code != 0
    assert 'already exists' in cli_error(result)


@pytest.mark.parametrize(('fmt', 'extension'), (('bps', '.bps'), ('vcdiff', '.vcdiff')))
def test_convert_in_directory(fmt: str, extension: str, source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''In a directory, a converted patch MUST be named after the source patch, and MUST NOT replace a file.'''
    target = tmp_path / 'out'
    target.mkdir()
    arguments = (fmt, str(source_file), str(ips_file), str(target))
    result = CliRunner().invoke(create_module.convert, arguments)
    assert result.exit_code == 0, result.output
    assert [path.name for path in target.iterdir()] == [f'{ips_file.stem}{extension}']
    result = CliRunner().invoke(create_module.convert, arguments)
    assert result.exit_code != 0
    assert 'already exists' in cli_error(result)


@pytest.mark.parametrize('mode', ('create', 'convert'))
def test_unsafe_member(mode: str, source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''The name of an input in an archive MUST be made safe before it is used in the directory.'''
    archive = tmp_path / 'input.zip'
    with ZipFile(archive, 'w') as file:
        file.writestr('CON.x', (source_file if mode == 'create' else ips_file).read_bytes())
    target = tmp_path / 'out'
    target.mkdir()
    member = f'{archive}/CON.x'
    if mode == 'create':
        result = CliRunner().invoke(create_module.create, ('ips', member, str(source_file), str(target)))
    else:
        result = CliRunner().invoke(create_module.convert, ('ips', str(source_file), member, str(target)))
    assert result.exit_code == 0, result.output
    assert [path.name for path in target.iterdir()] == ['CON_.ips']


@pytest.mark.parametrize('flags, magic', (((), b'PATCH'), (('ips32',), b'IPS32'), (('ips32=yes',), b'IPS32'), (('ips32=0',), b'PATCH')))
def test_create_ips32_flag(flags: tuple[str, ...], magic: bytes, tmp_path: Path) -> None:
    '''The ips32 flag MUST force IPS32 output, per https://zerosoft.zophar.net/ips.php and the IPS32 header.'''
    code, output, data = _create(tmp_path, 'ips', *flags)
    assert code == 0, output
    assert data is not None and data.startswith(magic)


@pytest.mark.parametrize('fmt, flags, adler', (
    ('vcdiff', (), False),
    ('vcdiff', ('xdelta3',), True),
    ('xdelta3', (), True),
    ('XDELTA3', (), True),
    ('xdelta3', ('xdelta3=false',), False),
))
def test_create_xdelta3_flag(fmt: str, flags: tuple[str, ...], adler: bool, tmp_path: Path) -> None:
    '''The xdelta3 flag, and the xdelta3 alias by default, MUST set the VCD_ADLER32 window indicator bit.'''
    code, output, data = _create(tmp_path, fmt, *flags)
    assert code == 0, output
    assert data is not None
    # RFC 3284 section 4.1: the header indicator follows the four magic bytes, and is zero
    # for an uncompressed patch, so the first window indicator follows it.
    assert data[0x4] == 0
    assert bool(data[0x5] & 0x4) is adler


def test_create_bps_prune_candidates_flag(tmp_path: Path) -> None:
    '''The BPS pruning flag MUST preserve the generated patch bytes.'''
    code, output, expected = _create(tmp_path, 'bps')
    assert code == 0, output
    code, output, pruned = _create(tmp_path, 'bps', 'prune-candidates')
    assert code == 0, output
    assert expected is not None
    assert pruned == expected


@pytest.mark.parametrize('fmt, flag, message', (
    ('ips', 'unknown', "Unknown flag 'unknown' for ips patches (supported: ips32, truncate)"),
    ('ups', 'ips32', "Unknown flag 'ips32' for ups patches (supported: none)"),
    ('ips', 'ips32=maybe', "Invalid boolean value 'maybe' for flag 'ips32'"),
))
def test_create_invalid_flag(fmt: str, flag: str, message: str, tmp_path: Path) -> None:
    '''Invalid flags MUST be rejected as usage errors without creating output.'''
    code, output, data = _create(tmp_path, fmt, flag)
    assert code == 2
    assert message in ' '.join(output.replace('│', '').split())
    assert data is None
    assert not tuple(tmp_path.glob('.frit-*'))


def test_create_repeated_flag(tmp_path: Path) -> None:
    '''Flags given more than once MUST be rejected.'''
    code, output, data = _create(tmp_path, 'ips', 'ips32', 'ips32=false')
    assert code == 2
    assert "Flag 'ips32' given more than once" in output
    assert data is None


def test_convert_flags(source_file: Path, tmp_path: Path) -> None:
    '''Conversion MUST pass flags to the target format.'''
    target = b'abXYef'
    ups = tmp_path / 'patch.ups'
    ups.write_bytes(UPSPatch.generate(BytesIO(b'abcdef'), BytesIO(target)))
    output = tmp_path / 'converted.ips'
    result = CliRunner().invoke(create_module.convert, ('--flag', 'ips32', 'ips', str(source_file), str(ups), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes().startswith(b'IPS32')


@pytest.mark.parametrize('mode', ('create', 'convert', 'convert-ups'))
@pytest.mark.parametrize('terminal', (False, True))
def test_create_progress(mode: str, terminal: bool, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Creation and conversion MUST show how far into the target the generated patch reaches, on a terminal only.

       Converting from a format that applies the whole patch before reading,
       such as UPS, MUST also show the application progress.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: terminal)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    source = tmp_path / 'source.bin'
    source.write_bytes(b'abcdef')
    target = tmp_path / 'target.bin'
    target.write_bytes(b'abXYef')
    output = tmp_path / 'out.ips'
    command = create_module.create if mode == 'create' else create_module.convert
    second = {'create': target, 'convert': ips_file, 'convert-ups': tmp_path / 'patch.ups'}[mode]
    if mode == 'convert-ups':
        second.write_bytes(UPSPatch.generate(BytesIO(b'abcdef'), BytesIO(b'abXYef')))
    result = CliRunner().invoke(command, ('ips', str(source), str(second), str(output)))
    assert result.exit_code == 0, result.output
    assert ('6/6 bytes' in unstyle(result.stderr)) is terminal
    assert ('Generating Patch' in result.stderr) is terminal
    assert ('Applying Patch' in result.stderr) is (terminal and mode == 'convert-ups')


def test_generate_progress_furthest(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The bar MUST track the furthest position reported, clamped to the total.'''
    from frit.core.file.patch import report_generated
    updates: list[int] = []

    class _Display:
        __slots__ = ()

        def __enter__(self: _Display) -> _Display:
            return self

        def __exit__(self: _Display, *args: object) -> None:
            pass

        def add_task(self: _Display, description: str, total: int) -> int:
            return 0

        def refresh(self: _Display) -> None:
            pass

        def update(self: _Display, task: int, completed: int, refresh: bool) -> None:
            updates.append(completed)

    monkeypatch.setattr(create_module, 'show_progress', lambda stream: True)
    monkeypatch.setattr(create_module, 'make_progress', lambda *args: _Display())
    monkeypatch.setattr(create_module.sys, 'stderr', SimpleNamespace(isatty=lambda: True))

    with create_module._generate_progress(10):
        for position in (4, 2, 4, 20):
            report_generated(position)

    assert updates == [4, 10, 10]


@pytest.mark.parametrize('flags, works', (((), False), (('--flag', 'truncate=false'), False), (('--flag', 'truncate'), True)))
def test_create_ips_truncation_flag(flags: tuple[str, ...], works: bool, tmp_path: Path) -> None:
    source = tmp_path / 'source.bin'
    source.write_bytes(b'abcd')
    target = tmp_path / 'target.bin'
    target.write_bytes(b'ab')
    output = tmp_path / 'output.ips'
    result = CliRunner().invoke(create_module.create, (*flags, 'ips', str(source), str(target), str(output)))
    if works:
        assert result.exit_code == 0, result.output
        assert output.read_bytes() == b'PATCHEOF\x00\x00\x02'
    else:
        assert result.exit_code != 0
        assert not output.exists()


def test_patch_errors_invalid_source_and_os_error() -> None:
    '''_patch_errors MUST exit with INVALID_SOURCE for InvalidSource and FAILED_TO_OPEN_FILE for OSError.'''
    import click

    from frit.frontend.cli.util import ExitStatus

    ctx = click.Context(create_module.create)
    with pytest.raises(click.exceptions.Exit) as exc_info:
        with create_module._patch_errors(ctx):
            raise create_module.InvalidSource('wrong source')
    assert exc_info.value.exit_code == ExitStatus.INVALID_SOURCE

    with pytest.raises(click.exceptions.Exit) as exc_info:
        with create_module._patch_errors(ctx):
            raise OSError('io boom')
    assert exc_info.value.exit_code == ExitStatus.FAILED_TO_OPEN_FILE


def test_convert_when_with_source_returns_same_patch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''convert MUST not re-enter the context manager when patch.with_source returns the same patch instance.'''
    from frit.core.registry import PATCH_REGISTRY

    source = tmp_path / 'source.bin'
    source.write_bytes(b'abcd')
    patch_file = tmp_path / 'change.ips'
    patch_file.write_bytes(b'PATCH\x00\x00\x01\x00\x01XEOF')
    output = tmp_path / 'out.ips'

    orig_get_patch = create_module.get_patch

    def patched_get_patch(*args: object, **kwargs: object) -> object:
        patch = orig_get_patch(*args, **kwargs)  # type: ignore[arg-type]
        monkeypatch.setattr(patch, 'with_source', lambda _f: patch)
        return patch

    monkeypatch.setattr(create_module, 'get_patch', patched_get_patch)
    monkeypatch.setattr(create_module, 'file_size', lambda _f: 4)
    monkeypatch.setattr(PATCH_REGISTRY['ips'], 'convert', classmethod(lambda _cls, _attached, _opts: b'PATCHEOF'))
    result = CliRunner().invoke(create_module.convert, ('ips', str(source), str(patch_file), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == b'PATCHEOF'
