# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for patch format selection in CLI commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click', 'dataclasses', 'frit.cli.patch.util', 'frit.cli.util', 'frit.file.patch', 'frit.file.patch.ups', 'frozendict', 'logging',
    'pytest', 'typing',
)

import logging

from dataclasses import replace
from typing import TYPE_CHECKING

import click
import pytest

from frozendict import frozendict

import frit.cli.patch.util as util_module

from frit.cli.patch.util import get_creatable_patch, get_patch, parse_generate_flags
from frit.cli.util import ExitStatus
from frit.file.patch import REGISTRY, CreatablePatch, GenerateFlag, InvalidPatch
from frit.file.patch.ups import UPSPatch

if TYPE_CHECKING:
    from pathlib import Path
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


@pytest.mark.parametrize('error', (InvalidPatch(), ValueError('bad'), IndexError('bad')))
@pytest.mark.parametrize('fmt', (None, 'ips'))
def test_parse_failure(
    error: Exception, fmt: str | None, ips_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Patches that fail to parse MUST exit with the bad-patch status, naming the format used.'''
    def fail(*args: object) -> None:
        raise error

    monkeypatch.setattr(util_module, 'load_patch', fail)
    caplog.set_level(logging.INFO)
    with click.Context(click.Command('test')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exit:
            get_patch(ctx, ips_file, fmt)
    assert exit.value.exit_code == ExitStatus.BAD_PATCH
    assert f'Parsing {ips_file} as ips patch failed' in caplog.text
    assert any(record.name == 'frit.cli.patch.util' and 'as a ips patch' in record.message for record in caplog.records)


@pytest.mark.parametrize('value, expected', (('9', 9), ('0x10', 0x10), ('-1', -1)))
def test_parse_int_flag(value: str, expected: int, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Integer flags MUST accept Python integer literals.'''
    flags = frozendict({'level': GenerateFlag(type=int, default=3, doc='Level.')})
    monkeypatch.setattr(UPSPatch, 'META', replace(UPSPatch.META, generate_flags=flags))
    assert parse_generate_flags(UPSPatch, 'ups', ()) == {'level': 3}
    assert parse_generate_flags(UPSPatch, 'ups', (f'level={value}',)) == {'level': expected}


@pytest.mark.parametrize('value', ('level', 'level=high', 'level=1.5'))
def test_parse_invalid_int_flag(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Integer flags MUST have a valid integer value.'''
    flags = frozendict({'level': GenerateFlag(type=int, default=3, doc='Level.')})
    monkeypatch.setattr(UPSPatch, 'META', replace(UPSPatch.META, generate_flags=flags))
    with pytest.raises(click.BadParameter, match='Invalid integer value'):
        parse_generate_flags(UPSPatch, 'ups', (value,))
