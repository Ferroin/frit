# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for patch format selection in CLI commands.'''

from typing import TYPE_CHECKING, Any
lazy import logging

lazy from dataclasses import replace

import pytest
lazy import click
lazy import rich_click

from frit.core.file.patch import REGISTRY, CreatablePatch, GenerateFlag, InvalidPatch
lazy import frit.frontend.cli.patch.util as util_module

lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.file.patch.ups import UPSPatch
lazy from frit.core.types.format import FormatMatch, LiteAutodetectionRegistry
lazy from frit.frontend.cli.patch.util import get_creatable_patch, get_patch, parse_generate_flags
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.core.file.patch.helpers import detection_only_format

if TYPE_CHECKING:
    from pathlib import Path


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
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(util_module, 'load_patch', fail)
    caplog.set_level(logging.INFO)
    with click.Context(click.Command('test')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exit:
            get_patch(ctx, ips_file, fmt)
    assert exit.value.exit_code == ExitStatus.BAD_PATCH
    assert f'Parsing {ips_file} as ips patch failed' in caplog.text
    assert any(record.name == 'frit.frontend.cli.patch.util' and 'as a ips patch' in record.message for record in caplog.records)


@pytest.mark.parametrize('fmt', (None, 'detect'))
def test_detection_only(fmt: str | None, tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Patches in formats that can only be detected MUST exit with the invalid-format status.'''
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_manager=None)
    registry.register(detection_only_format())
    monkeypatch.setattr(util_module, 'REGISTRY', registry)
    path = tmp_path / 'patch.det'
    path.write_bytes(b'patch')
    with click.Context(click.Command('test')) as ctx:
        with pytest.raises(click.exceptions.Exit) as exit:
            get_patch(ctx, path, fmt)
    assert exit.value.exit_code == ExitStatus.INVALID_FORMAT
    assert 'Detection-only patch files can be detected but not read' in caplog.text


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


@pytest.mark.parametrize('fmt', (None, 'ips'))
def test_get_patch(fmt: str | None, ips_file: Path) -> None:
    '''Patches MUST be loaded using the requested or uniquely detected format.'''
    with click.Context(click.Command('test')) as ctx:
        patch = get_patch(ctx, ips_file, fmt)
    assert isinstance(patch, IPSPatch)


def test_get_patch_exclude_formats(ips_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Formats listed in skip_formats MUST NOT be considered during autodetection.'''
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_patch(ctx, ips_file, skip_formats=('ips',))
    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert f'Could not determine format of {ips_file}' in caplog.text


def test_get_patch_unknown_format(ips_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Unrecognized patch formats MUST exit with the invalid-format status.'''
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_patch(ctx, ips_file, 'bogus')
    assert exit.value.exit_code == ExitStatus.INVALID_FORMAT
    assert 'bogus is not a recognized patch format' in caplog.text


@pytest.mark.parametrize('fmt', (None, 'ips'))
def test_get_patch_open_failure(fmt: str | None, ips_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Patches that cannot be opened MUST exit with the failed-to-open status.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(util_module, 'load_patch', fail)
    monkeypatch.setattr(type(REGISTRY), 'detect_format', fail)
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_patch(ctx, ips_file, fmt)
    assert exit.value.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert f'Failed to open file {ips_file}' in caplog.text


def test_get_patch_undetected(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Patches of unknown format MUST exit with the autodetection-failed status.'''
    path = tmp_path / 'unknown.bin'
    path.write_bytes(b'not a patch')
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_patch(ctx, path)
    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert f'Could not determine format of {path}' in caplog.text


def test_get_patch_ambiguous(ips_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''When several patch formats are detected, the user MUST be prompted to choose one of them.'''
    offered: list[str] = []

    def prompt(text: str, *, type: click.Choice, **kwargs: object) -> str:
        assert kwargs.get('err') is True
        offered.extend(str(choice) for choice in type.choices)
        return 'ips'

    detected = [(UPSPatch, FormatMatch.FULL_MATCH), (IPSPatch, FormatMatch.FULL_MATCH)]
    monkeypatch.setattr(type(REGISTRY), 'detect_format', lambda self, path, **kwargs: detected)
    monkeypatch.setattr(rich_click, 'prompt', prompt)
    with click.Context(click.Command('test')) as ctx:
        patch = get_patch(ctx, ips_file)
    assert isinstance(patch, IPSPatch)
    assert offered == ['ips', 'ups']
    assert 'Multiple patch formats detected: ups ips' in caplog.text
