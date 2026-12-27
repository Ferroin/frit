# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for automatic patch output safety.'''

from typing import TYPE_CHECKING
lazy import gzip

lazy from click.testing import CliRunner

lazy from frit.frontend.cli.patch.auto import AUTO_CMD, auto_apply, auto_list
lazy from tests.frontend.cli.helpers import cli_error

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_auto_preserves_input(source_file: Path, ips_file: Path) -> None:
    '''Automatic patching MUST reject an output that aliases its input.'''
    result = CliRunner().invoke(auto_apply, (str(source_file), str(source_file)))
    assert result.exit_code != 0
    assert 'already exists' in cli_error(result)
    assert source_file.read_bytes() == b'abcdef'


def test_auto_new_output(source_file: Path, ips_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Automatic patching MUST discover candidates once and publish a complete new file.'''
    from unittest.mock import Mock

    from frit.core.file import patch
    from frit.frontend.cli.patch import auto

    discover = Mock(wraps=patch.autopatch_candidates)
    monkeypatch.setattr(patch, 'autopatch_candidates', discover)
    monkeypatch.setattr(auto, 'autopatch_candidates', discover)
    output = tmp_path / 'output'
    result = CliRunner().invoke(auto_apply, (str(source_file), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == b'abXYef'
    discover.assert_called_once()
    assert source_file.read_bytes() == b'abcdef'
    assert not tuple(tmp_path.glob('.frit-*'))


def test_auto_list_paths(source_file: Path, ips_file: Path) -> None:
    '''Listing MUST print patch paths rather than internal objects.'''
    result = CliRunner().invoke(auto_list, (str(source_file),))
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f'Results\n└── {ips_file}'


def test_auto_list_long_paths(source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Listing MUST print long patch paths on a single line.'''
    directory = tmp_path / ' '.join(('long directory name',) * 8)
    directory.mkdir()
    source = directory / source_file.name
    patch = directory / ips_file.name
    source.write_bytes(source_file.read_bytes())
    patch.write_bytes(ips_file.read_bytes())
    result = CliRunner().invoke(auto_list, (str(source),))
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f'Results\n└── {patch}'


def test_auto_no_patches(tmp_path: Path) -> None:
    '''Inputs without patches MUST exit with the no-patches status.'''
    source = tmp_path / 'lonely.bin'
    source.write_bytes(b'abc')
    result = CliRunner().invoke(auto_apply, (str(source), str(tmp_path / 'output')))
    assert result.exit_code == 9


def test_auto_inapplicable(source_file: Path, tmp_path: Path) -> None:
    '''Inputs whose patches all fail MUST exit with the patch-failed status.'''
    (tmp_path / 'source.ips').write_bytes(b'not a patch')
    output = tmp_path / 'output'
    result = CliRunner().invoke(auto_apply, (str(source_file), str(output)))
    assert result.exit_code == 8
    assert not output.exists()


def test_auto_group(source_file: Path, ips_file: Path) -> None:
    '''The auto command group MUST dispatch to its subcommands.'''
    result = CliRunner().invoke(AUTO_CMD, ('list', str(source_file)))
    assert result.exit_code == 0, result.output
    assert result.output == f'Results\n└── {ips_file}\n'


def test_auto_list_exclude(source_file: Path, ips_file: Path) -> None:
    '''Listing MUST treat patches in formats listed in --exclude-patch-formats as if they did not exist.'''
    result = CliRunner().invoke(auto_list, ('--exclude-patch-formats', 'ips', str(source_file)))
    assert result.exit_code == 0, result.output
    assert result.output.strip() == '[]'


def test_auto_apply_exclude(source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Automatic patching MUST treat patches in formats listed in --exclude-patch-formats as if they did not exist.'''
    result = CliRunner().invoke(auto_apply, ('--exclude-patch-formats', 'ips', str(source_file), str(tmp_path / 'output')))
    assert result.exit_code == 9


def test_auto_exclude_container_formats(tmp_path: Path) -> None:
    '''Files in container formats listed in --exclude-container-formats MUST be named as plain files when finding patches.'''
    source = tmp_path / 'game.bin.gz'
    source.write_bytes(gzip.compress(b'abcdef'))
    (tmp_path / 'game.ips').write_bytes(b'PATCH\x00\x00\x00\x00\x01XEOF')
    (tmp_path / 'game.bin.ips').write_bytes(b'PATCH\x00\x00\x00\x00\x01YEOF')

    result = CliRunner().invoke(auto_list, (str(source),))
    assert result.exit_code == 0, result.output
    assert result.output == f'Results\n└── {tmp_path / "game.ips"}\n'

    result = CliRunner().invoke(auto_list, ('--exclude-container-formats', 'gz', str(source)))
    assert result.exit_code == 0, result.output
    assert result.output == f'Results\n└── {tmp_path / "game.bin.ips"}\n'

    output = tmp_path / 'output'
    result = CliRunner().invoke(auto_apply, ('--exclude-container-formats', 'gzip', str(source), str(output)))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == b'Y' + source.read_bytes()[1:]


def test_auto_apply_patch_limits(source_file: Path, ips_file: Path, tmp_path: Path) -> None:
    '''Automatic patching MUST enforce the configured `limits.patch` resource limits.'''
    from frit.frontend.cli.core import CLI
    from frit.frontend.cli.util import ExitStatus

    cfg = tmp_path / 'config.yaml'
    cfg.write_text('version: 1\nlimits:\n  patch:\n    max-patch-size: 1\n', encoding='utf-8')

    result = CliRunner().invoke(CLI, ('--config-file', str(cfg), 'patch', 'auto', 'apply', str(source_file), str(tmp_path / 'output')))
    assert result.exit_code == ExitStatus.PATCH_FAILED
