# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.cli.rom.util.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.rom.util',
    'frit.file.patch.ips',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import click
import pytest

from frit.cli.rom.util import get_rom
from frit.file.patch.ips import IPSPatch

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
