# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.cli.container.util.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.container.util',
    'frit.cli.util',
    'frit.core.file.container',
    'frit.core.file.container.gzip',
    'frit.core.file.container.zip',
    'frit.core.types.format',
    'pathlib',
    'pytest',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

import click
import pytest

from frit.cli.container.util import get_container
from frit.cli.util import ExitStatus
from frit.core.file.container import REGISTRY
from frit.core.file.container.gzip import GZip
from frit.core.file.container.zip import Zip
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('fmt', (None, 'zip'))
def test_get_container(fmt: str | None, zip_file: Path) -> None:
    '''Containers MUST be loaded in the detected or requested format.'''
    with click.Context(click.Command('test')) as ctx:
        container = get_container(ctx, zip_file, fmt)

    assert isinstance(container, Zip)
    assert container.members == ('game.bin',)


def test_get_container_exclude_formats(zip_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Formats listed in skip_formats MUST NOT be considered during autodetection.'''
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_container(ctx, zip_file, skip_formats=('zip',))

    assert exit.value.exit_code == ExitStatus.AUTODETECTION_FAILED
    assert f'Could not determine format of {zip_file}' in caplog.text


def test_get_container_unknown_format(zip_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Unrecognized container formats MUST exit with the invalid-format status.'''
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_container(ctx, zip_file, 'bogus')

    assert exit.value.exit_code == ExitStatus.INVALID_FORMAT
    assert 'bogus is not a recognized container format' in caplog.text


@pytest.mark.parametrize('fmt', (None, 'zip'))
def test_get_container_open_failure(
    fmt: str | None, zip_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Containers that cannot be opened MUST exit with the failed-to-open status.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(Path, 'open', fail)
    monkeypatch.setattr(type(REGISTRY), 'detect_format', fail)

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_container(ctx, zip_file, fmt)

    assert exit.value.exit_code == ExitStatus.FAILED_TO_OPEN_FILE
    assert f'Failed to open file {zip_file}' in caplog.text


def test_get_container_bad_structure(gzip_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Files without a valid structure for the requested format MUST exit with the bad-container status.'''
    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_container(ctx, gzip_file, 'zip')

    assert exit.value.exit_code == ExitStatus.BAD_CONTAINER
    assert f'Parsing {gzip_file} as zip container failed' in caplog.text


def test_get_container_detected_bad_structure(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Files only detected by their name MUST exit with the bad-container status.'''
    path = tmp_path / 'set.zip'
    path.write_bytes(b'not a ZIP archive')

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_container(ctx, path)

    assert exit.value.exit_code == ExitStatus.BAD_CONTAINER
    assert f'Parsing {path} as zip container failed' in caplog.text


def test_get_container_parse_failure(zip_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors raised while parsing a container MUST exit with the bad-container status.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise ValueError

    monkeypatch.setattr(Zip, '__init__', fail)

    with click.Context(click.Command('test')) as ctx, pytest.raises(click.exceptions.Exit) as exit:
        get_container(ctx, zip_file, 'zip')

    assert exit.value.exit_code == ExitStatus.BAD_CONTAINER
    assert f'Parsing {zip_file} as zip container failed' in caplog.text


def test_get_container_ambiguous(gzip_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''When several container formats are detected, the user MUST be prompted to choose one of them.'''
    offered: list[str] = []

    def prompt(text: str, *, type: click.Choice, **kwargs: object) -> str:
        assert kwargs.get('err') is True
        offered.extend(str(choice) for choice in type.choices)
        return 'gzip'

    detected = [(Zip, FormatMatch.FULL_MATCH), (GZip, FormatMatch.FULL_MATCH)]
    monkeypatch.setattr(type(REGISTRY), 'detect_format', lambda self, path, **kwargs: detected)
    monkeypatch.setattr(click, 'prompt', prompt)

    with click.Context(click.Command('test')) as ctx:
        container = get_container(ctx, gzip_file)

    assert isinstance(container, GZip)
    assert offered == ['gzip', 'zip']
    assert 'Multiple container formats detected: zip gzip' in caplog.text
