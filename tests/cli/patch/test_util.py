# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for patch format selection in CLI commands.'''

from __future__ import annotations

__lazy_modules__: Final = ('click', 'frit.cli.patch.util', 'frit.file.patch', 'pytest', 'typing')

from typing import TYPE_CHECKING

import click
import pytest

from frit.cli.patch.util import get_creatable_patch
from frit.file.patch import REGISTRY, CreatablePatch

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('fmt', ('ips', 'ups', 'bps', 'vcdiff', 'xdelta3'))
def test_creatable_class(fmt: str) -> None:
    '''Creatable formats and aliases MUST return the registered class, without instantiation.'''
    with click.Context(click.Command('test')) as ctx:
        result = get_creatable_patch(ctx, fmt)
    assert result is REGISTRY[fmt]
    assert issubclass(result, CreatablePatch)


@pytest.mark.parametrize('fmt', ('bsdiff', 'rup', 'ninja2'))
def test_noncreatable_class(fmt: str, caplog: pytest.LogCaptureFixture) -> None:
    '''Read-only patch formats MUST exit with the invalid-format status.'''
    with click.Context(click.Command('test')) as ctx:
        with pytest.raises(click.exceptions.Exit) as error:
            get_creatable_patch(ctx, fmt)
    assert error.value.exit_code == 5
    assert 'does not support patch creation' in caplog.text
