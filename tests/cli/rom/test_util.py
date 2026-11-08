# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.cli.rom.util.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.rom.util',
    'frit.cli.util',
    'frit.file.patch.ips',
    'frit.registry',
    'frit.rom.exceptions',
    'frit.types.format',
    'io',
    'pytest',
    'tests.helpers',
    'types',
    'typing',
)

from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING

import click
import pytest

import frit.cli.rom.util as util_module

from frit.cli.rom.util import get_rom
from frit.cli.util import ExitStatus
from frit.file.patch.ips import IPSPatch
from frit.registry import FORMAT_REGISTRY
from frit.rom.exceptions import ROMTooSmall
from frit.types.format import FormatMatch

from ...helpers import ambiguous_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

INES: Final = 'nintendo-entertainment-system-ines'


@pytest.mark.parametrize('patched', (False, True))
def test_detection_uses_patches(
    patched: bool, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Format autodetection MUST run on the ROM data with the requested softpatches applied.'''
    data = get_test_data('240pee.nes').read_bytes()
    damaged = b'XXXX' + data[0x4:]
    path = tmp_path / 'game.rom'
    path.write_bytes(damaged)
    patch = tmp_path / 'restore.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(damaged), BytesIO(data)))
    offered: list[str] = []

    def prompt(text: str, *, type: click.Choice, **kwargs: object) -> str:
        offered.extend(str(choice) for choice in type.choices)
        return INES if INES in offered else 'nintendo-entertainment-system-raw'

    monkeypatch.setattr(click, 'prompt', prompt)

    with click.Context(click.Command('test')) as ctx:
        rom = get_rom(ctx, path, patches=(patch,) if patched else (), autopatch=False)

    assert (INES in offered) is patched
    assert (rom.META.id == INES) is patched


def test_undetectable_archive(get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Archives without a default member MUST fail autodetection with an explanation, without prompting for a format.'''
    path = ambiguous_archive(get_test_data, tmp_path)
    messages: list[str] = []

    def prompt(*args: object, **kwargs: object) -> str:
        raise AssertionError('Prompted for a format')

    monkeypatch.setattr(click, 'prompt', prompt)
    monkeypatch.setattr(util_module, 'log_message', lambda log, level, msg: messages.append(msg))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, patches=(), autopatch=False)

    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert messages == [f'Cannot determine format of {path}: the archive has no default member']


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
    monkeypatch.setattr(util_module, 'log_message', lambda log, level, msg: messages.append(msg))

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_rom(ctx, path, patches=(), autopatch=False)

    assert exit.value.exit_code == ExitStatus.BAD_ROM
    assert messages == [f'Parsing {path} as failing-format ROM failed']
