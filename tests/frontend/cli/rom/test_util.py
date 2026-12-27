# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.cli.rom.util.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile

import pytest
lazy import click
lazy import rich_click

from frit.core.rom.exceptions import ROMTooSmall
from frit.frontend.cli.util import ExitStatus
lazy import frit.frontend.cli.rom.util as util_module

lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from frit.frontend.cli.rom.util import get_rom

lazy from ....helpers import undetectable_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

INES: Final = 'nintendo-entertainment-system-ines'
NES2: Final = 'nintendo-entertainment-system-nes2.0'


def test_patch_detection_skips_formats(tmp_path: Path) -> None:
    '''Formats listed in skip_patch_formats MUST NOT be considered during autodetection of patches.'''
    path = tmp_path / 'game.bin'
    path.write_bytes(b'rom')
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(b'rom'), BytesIO(b'ROM')))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, patches=(patch,), autopatch=False, skip_patch_formats=('ips',))

    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED


@pytest.mark.parametrize('skip', (False, True))
def test_autopatch_skips_formats(
    skip: bool, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Softpatch files in formats listed in skip_patch_formats MUST be ignored by detection and loading.'''
    data = get_test_data('240pee.nes').read_bytes()
    damaged = b'XXXX' + data[0x4:]
    path = tmp_path / 'game.nes'
    path.write_bytes(damaged)
    (tmp_path / 'game.ips').write_bytes(IPSPatch.generate(BytesIO(damaged), BytesIO(data)))
    monkeypatch.setattr(rich_click, 'prompt', lambda text, *, type, **kwargs: 'nintendo-entertainment-system-raw')

    with click.Context(click.Command('test')) as ctx:
        rom = get_rom(ctx, path, autopatch=True, skip_patch_formats=('ips',) if skip else ())

    assert rom.META.id == ('nintendo-entertainment-system-raw' if skip else NES2)


@pytest.mark.parametrize('patched', (False, True))
def test_detection_uses_patches(
    patched: bool, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Format autodetection MUST run on the ROM data with the requested softpatches applied.'''
    data = get_test_data('240pee.nes').read_bytes()
    damaged = b'XXXX' + data[0x4:]
    path = tmp_path / 'game.nes'
    path.write_bytes(damaged)
    patch = tmp_path / 'restore.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(damaged), BytesIO(data)))
    offered: list[str] = []

    def prompt(text: str, *, type: click.Choice, **kwargs: object) -> str:
        offered.extend(str(choice) for choice in type.choices)
        return NES2 if NES2 in offered else 'nintendo-entertainment-system-raw'

    monkeypatch.setattr(rich_click, 'prompt', prompt)

    with click.Context(click.Command('test')) as ctx:
        rom = get_rom(ctx, path, patches=(patch,) if patched else (), autopatch=False)

    assert 'nintendo-entertainment-system-raw' not in offered
    assert (rom.META.id == NES2) is patched


def test_detection_skips_formats(get_test_data: Callable[[str], Path]) -> None:
    '''Formats listed in skip_formats MUST NOT be considered during autodetection.'''
    with click.Context(click.Command('test')) as ctx:
        rom = get_rom(ctx, get_test_data('240pee.nes'), autopatch=False, skip_formats=(NES2,))

    assert rom.META.id == INES


def test_detection_skips_container_formats(get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Container formats listed in skip_container_formats MUST NOT be used when detecting or loading the ROM.'''
    path = tmp_path / 'set.zip'

    with ZipFile(path, 'w') as archive:
        archive.write(get_test_data('240pee.nes'), '240pee.nes')

    with click.Context(click.Command('test')) as ctx:
        assert get_rom(ctx, path, autopatch=False, skip_formats=(NES2,)).path == path / '240pee.nes'
        assert get_rom(ctx, path, INES, autopatch=False).path == path / '240pee.nes'

    messages: list[str] = []
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit_info:
        get_rom(ctx, path, autopatch=False, skip_container_formats=('zip',))

    assert exit_info.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert messages == [f'Could not determine format of {path}']

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit_info:
        get_rom(ctx, path, INES, autopatch=False, skip_container_formats=('zip',))

    assert exit_info.value.exit_code == ExitStatus.BAD_ROM


def test_format_prompt_uses_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    '''When several ROM formats are detected, the message and prompt MUST be written only to stderr.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    first = SimpleNamespace(META=SimpleNamespace(id='first-format'))
    chosen = SimpleNamespace(META=SimpleNamespace(id='second-format'))
    detected = [(first, FormatMatch.FULL_MATCH), (chosen, FormatMatch.FULL_MATCH)]
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', lambda self, *args, **kwargs: detected)
    monkeypatch.setattr(type(FORMAT_REGISTRY), '__getitem__', lambda self, key: lambda *args, **kwargs: key)

    def prompt(text: str, *, type: click.Choice, **kwargs: object) -> str:
        assert kwargs.get('err') is True
        return 'second-format'

    monkeypatch.setattr(rich_click, 'prompt', prompt)

    with click.Context(click.Command('test')) as ctx:
        assert get_rom(ctx, path, patches=(), autopatch=False) == 'second-format'

    captured = capsys.readouterr()
    assert captured.out == ''
    assert captured.err == 'Multiple ROM formats detected: first-format second-format\n'


def test_undetectable_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Archives with no single file to check MUST fail autodetection with an explanation, without prompting for a format.'''
    path = undetectable_archive(tmp_path)
    messages: list[str] = []

    def prompt(*args: object, **kwargs: object) -> str:
        raise AssertionError('Prompted for a format')

    monkeypatch.setattr(rich_click, 'prompt', prompt)
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, patches=(), autopatch=False)

    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert messages == [f'Cannot determine format of {path}: the archive holds more than one file that may be the ROM']


def test_parse_failure_names_format(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs that fail to parse after autodetection MUST name the detected format.'''
    class Failing:
        __slots__ = ()
        META = SimpleNamespace(id='failing-format')

        def __init__(self: Failing, *args: object, **kwargs: object) -> None:
            raise ROMTooSmall

    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    messages: list[str] = []
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', lambda self, *args, **kwargs: [(Failing, FormatMatch.FULL_MATCH)])
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, patches=(), autopatch=False)

    assert exit.value.exit_code == ExitStatus.BAD_ROM
    assert messages == [f'Parsing {path} as failing-format ROM failed']


def test_ambiguous_format_calls_on_ambiguous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''When multiple formats match, get_rom MUST invoke on_ambiguous before prompting.'''
    class First:
        __slots__ = ()
        META = SimpleNamespace(id='first-format')

        def __init__(self: First, *args: object, **kwargs: object) -> None:
            pass

    class Second:
        __slots__ = ()
        META = SimpleNamespace(id='second-format')

        def __init__(self: Second, *args: object, **kwargs: object) -> None:
            pass

    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    called: list[bool] = []
    monkeypatch.setattr(
        type(FORMAT_REGISTRY), 'detect_format',
        lambda self, *args, **kwargs: [(First, FormatMatch.FULL_MATCH), (Second, FormatMatch.FULL_MATCH)],
    )
    monkeypatch.setattr(type(FORMAT_REGISTRY), '__getitem__', lambda self, key: First if key == 'first-format' else Second)
    monkeypatch.setattr(util_module.click, 'prompt', lambda *args, **kwargs: 'first-format')

    with click.Context(click.Command('test')) as ctx:
        rom: object = get_rom(ctx, path, patches=(), autopatch=False, on_ambiguous=lambda: called.append(True))

    assert isinstance(rom, First)
    assert called == [True]


def test_raise_header_errors_reraises_bad_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''When raise_header_errors is True, get_rom MUST re-raise BadHeader instead of exiting.'''
    from frit.core.rom.header.exceptions import BadHeader

    class BadHeaderFormat:
        __slots__ = ()
        META = SimpleNamespace(id='bad-header-format')

        def __init__(self: BadHeaderFormat, *args: object, **kwargs: object) -> None:
            raise BadHeader('bad header')

    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    monkeypatch.setattr(
        type(FORMAT_REGISTRY), 'detect_format',
        lambda self, *args, **kwargs: [(BadHeaderFormat, FormatMatch.FULL_MATCH)],
    )

    with click.Context(click.Command('test')) as ctx, pytest.raises(BadHeader, match='bad header'):
        get_rom(ctx, path, patches=(), autopatch=False, raise_header_errors=True)


def test_explicit_format(get_test_data: Callable[[str], Path]) -> None:
    '''ROMs MUST be loaded with an explicitly requested format without autodetection.'''
    with click.Context(click.Command('test')) as ctx:
        rom = get_rom(ctx, get_test_data('240pee.nes'), INES, autopatch=False)
    assert rom.META.id == INES


@pytest.mark.parametrize('error, status, message', (
    (OSError, ExitStatus.FAILED_TO_OPEN_FILE, 'Failed to open file {path}'),
    (ROMTooSmall, ExitStatus.BAD_ROM, 'Parsing {path} as failing-format ROM failed'),
))
def test_explicit_format_failure(
    error: type[Exception], status: ExitStatus, message: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''ROMs that fail to load with an explicitly requested format MUST exit with a matching status.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    messages: list[str] = []
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'get', lambda self, fmt, default: fail)
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, 'failing-format', autopatch=False)

    assert exit.value.exit_code == status
    assert messages == [message.format(path=path)]


def test_unknown_format(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Unrecognized ROM formats MUST exit with the invalid-format status.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    messages: list[str] = []
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, 'bogus', autopatch=False)

    assert exit.value.exit_code == ExitStatus.INVALID_FORMAT
    assert messages == ['bogus is not a recognized ROM format']


def test_undetected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs of unknown format MUST exit with the autodetection-failed status.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a ROM')
    messages: list[str] = []
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, autopatch=False)

    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert messages == [f'Could not determine format of {path}']


def test_detection_open_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs that cannot be read during autodetection MUST exit with the failed-to-open status.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError

    path = tmp_path / 'game.rom'
    path.write_bytes(b'rom')
    messages: list[str] = []
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', fail)
    monkeypatch.setattr(util_module._LOGGER, 'handle', lambda record: messages.append(record.getMessage()))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, autopatch=False)

    assert exit.value.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert messages == [f'Failed to open file {path}']
