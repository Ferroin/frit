# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.cli.format_id.'''

from typing import TYPE_CHECKING, Any
lazy import json

import click
import pytest

lazy from click.testing import CliRunner

from frit.core.types.format import FormatBase, FormatMatch, LiteAutodetectionRegistry, _FormatMeta
from frit.frontend.cli.format_id import FormatIDType
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self

    from frit.core.file import FileObjectInfo


class _AlphaFormat(FormatBase, meta=_FormatMeta, name='Alpha', id='alpha', file_extensions=frozenset({'.alpha'}),
                   aliases=frozenset({'Alpha-Alias'})):
    '''Format used by the tests.'''
    __slots__ = ('path',)

    def __init__(self: Self, path: Path) -> None:
        self.path = path

    @classmethod
    def _match_format(cls: type[_AlphaFormat], file: Path | FileObjectInfo) -> FormatMatch:
        return FormatMatch.NO_MATCH


class _BetaFormat(_AlphaFormat, meta=_FormatMeta, name='Beta', id='Beta', file_extensions=frozenset({'.beta'})):
    '''Format registered after the parameter type is created.'''
    __slots__ = ()


@pytest.fixture
def registry() -> LiteAutodetectionRegistry[_AlphaFormat]:
    '''Provide a registry holding _AlphaFormat.'''
    ret: LiteAutodetectionRegistry[_AlphaFormat] = LiteAutodetectionRegistry(plugin_manager=None)
    ret.register(_AlphaFormat)
    return ret


def _command(registry: LiteAutodetectionRegistry[_AlphaFormat]) -> click.Command:
    '''Create a command echoing its format argument.'''
    @click.command()
    @click.argument('fmt', type=FormatIDType(lambda: registry, 'test'))
    def command(fmt: str) -> None:
        click.echo(fmt)

    return command


@pytest.mark.parametrize(('value', 'expected'), (('alpha', 'alpha'), ('ALPHA', 'alpha'), ('alpha-alias', 'Alpha-Alias'), ('beta', 'Beta')))
def test_convert(registry: LiteAutodetectionRegistry[_AlphaFormat], value: str, expected: str) -> None:
    '''IDs and aliases MUST be matched ignoring case, including formats registered after the type was created.'''
    command = _command(registry)
    registry.register(_BetaFormat)

    result = CliRunner().invoke(command, (value,))

    assert result.exit_code == 0, result.output
    assert result.output == f'{expected}\n'


def test_convert_unknown(registry: LiteAutodetectionRegistry[_AlphaFormat]) -> None:
    '''Unknown format IDs MUST be rejected as a usage error naming the kind of format.'''
    result = CliRunner().invoke(_command(registry), ('bogus',))

    assert result.exit_code == 2
    assert "Unknown test format ID: 'bogus'" in result.output


def test_convert_non_string(registry: LiteAutodetectionRegistry[_AlphaFormat]) -> None:
    '''Values that are not strings MUST be rejected.'''
    with pytest.raises(click.BadParameter):
        FormatIDType(lambda: registry, 'test').convert(1, None, None)


def test_choices_and_metavar(registry: LiteAutodetectionRegistry[_AlphaFormat]) -> None:
    '''The choices MUST list the sorted IDs and aliases, and the metavar MUST be FORMAT.'''
    param_type = FormatIDType(lambda: registry, 'test')
    command = _command(registry)

    assert param_type.choices == ('Alpha-Alias', 'alpha')
    assert param_type.get_metavar(command.params[0], click.Context(command)) == 'FORMAT'


def test_shell_complete(registry: LiteAutodetectionRegistry[_AlphaFormat]) -> None:
    '''Completion MUST offer the IDs and aliases starting with the incomplete value, ignoring case.'''
    registry.register(_BetaFormat)
    command = _command(registry)
    param_type = FormatIDType(lambda: registry, 'test')

    items = param_type.shell_complete(click.Context(command), command.params[0], 'AL')

    assert [x.value for x in items] == ['Alpha-Alias', 'alpha']


@pytest.mark.parametrize(('kind', 'format_id'), (('rom', 'nes'), ('patch', 'ips'), ('container', 'zip'), ('dat', 'logiqx')))
def test_format_info_ignores_case(kind: str, format_id: str) -> None:
    '''format info MUST match FORMAT_ID ignoring case, as format options do.'''
    runner = CliRunner()
    expected = runner.invoke(CLI, ('--output-format', 'json', kind, 'format', 'info', format_id))
    assert expected.exit_code == 0, expected.output
    result = runner.invoke(CLI, ('--output-format', 'json', kind, 'format', 'info', format_id.upper()))
    assert result.exit_code == 0, result.output
    assert result.stdout == expected.stdout


@pytest.mark.parametrize(('kind', 'format_id'), (
    ('rom', 'nintendo-64-native'), ('patch', 'vcdiff'), ('container', 'zstd'), ('dat', 'logiqx-xml'),
))
def test_format_info_preferred_extension(kind: str, format_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''format info MUST show the configured extension instead of the one that the format prefers itself.'''
    registries: dict[str, Any] = {'rom': FORMAT_REGISTRY, 'patch': PATCH_REGISTRY, 'container': CONTAINER_REGISTRY, 'dat': DATABASE_REGISTRY}
    registry = registries[kind]
    monkeypatch.setattr(registry._find(registry[format_id]), 'preferred_extension', '.other')
    result = CliRunner().invoke(CLI, ('--output-format', 'json', kind, 'format', 'info', format_id))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['preferred_extension'] == '.other'
