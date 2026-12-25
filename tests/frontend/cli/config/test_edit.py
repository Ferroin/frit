# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration editing commands.'''


from typing import TYPE_CHECKING, Annotated, get_args
lazy import dataclasses
lazy import json
lazy import stat
lazy import tomllib
lazy import types

lazy from pathlib import Path

import pytest
lazy import yaml

lazy from click.testing import CliRunner, Result

from frit.config import Config, MCPConfig
from frit.config.model import LoggingConfig
from frit.frontend.cli.config.setup import _document as document
lazy import frit.frontend.cli.config.setup as setup_command

lazy from frit.config import ConfigError, load_config_file
lazy from frit.config.model import PluginSettings
lazy from frit.core.filelock import FileLock
lazy from frit.frontend.cli.core import CLI
lazy from tests.helpers import require_permissions, require_symlinks

if TYPE_CHECKING:
    from typing import Final

    from pydantic import BaseModel


def _option(model: type[BaseModel], key: str) -> document.Option:
    return next(x for x in document.options(model) if x.key == key)


def _run(path: Path | None, *lines: str, args: tuple[str, ...] = ()) -> Result:
    '''Run the menu editor on `path` with `lines` as input.'''
    command = (*args, 'config', 'setup', *(() if path is None else (str(path),)))
    return CliRunner().invoke(CLI, command, input=''.join(f'{x}\n' for x in lines))


# Indices of options in the menus, which follow the declaration order of the models.
TOP: Final = frozendict({x.key: str(i) for i, x in enumerate(document.options(Config), 1)})
LOGGING: Final = frozendict({x.key: str(i) for i, x in enumerate(document.options(LoggingConfig), 1)})
MCP: Final = frozendict({x.key: str(i) for i, x in enumerate(document.options(MCPConfig), 1)})


def test_options() -> None:
    '''Options MUST be described by their key, kind, nullability, and default, and required options MUST be left out.'''
    by_key = {x.key: x for x in document.options(Config)}
    assert 'version' not in by_key
    assert by_key['concurrency'].kind is document.Kind.SECTION
    assert by_key['mcp'].kind is document.Kind.SECTION
    assert by_key['mcp'].default == MCPConfig()
    assert not by_key['mcp'].nullable
    assert by_key['dats'].kind is document.Kind.TEXT
    assert by_key['dats'].nullable
    assert by_key['exclude-formats'].kind is document.Kind.SECTION
    assert by_key['plugins'].kind is document.Kind.MAPPING

    level = _option(LoggingConfig, 'level')
    assert level.kind is document.Kind.CHOICE
    assert level.choices == ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'NONE')
    assert level.default == 'NONE'

    assert by_key['state-dir'].kind is document.Kind.TEXT
    assert not by_key['state-dir'].nullable
    cli_model = by_key['cli'].model
    assert cli_model is not None
    assert _option(cli_model, 'autopatch').kind is document.Kind.BOOL
    exclude = by_key['exclude-formats'].model
    assert exclude is not None
    assert _option(exclude, 'rom').kind is document.Kind.LIST
    concurrency = by_key['concurrency'].model
    assert concurrency is not None
    assert _option(concurrency, 'readers').kind is document.Kind.VALUE


def test_editor_updates_local_files_default(tmp_path: Path) -> None:
    path = tmp_path / 'config.yaml'
    path.write_text('version: 1\nmcp: {transport: http}\n')
    result = _run(path, TOP['mcp'], MCP['transport'], 'stdio', 'q', 'y')
    assert result.exit_code == 0, result.output
    assert 'local-files = false (default)' in result.output
    assert 'local-files = true (default)' in result.output


def test_unwrap_union() -> None:
    '''Unions of several types other than `None` MUST be kept, with their nullability.'''
    annotation, nullable = document._unwrap(PluginSettings)
    assert nullable
    assert len(get_args(annotation)) == 2
    assert type(None) not in get_args(annotation)
    assert document._unwrap(types.NoneType | int) == (int, True)
    assert document._unwrap(Annotated[int, 'x']) == (int, False)


def test_get_value() -> None:
    '''Values MUST be looked up by their path, with `UNSET` for missing values.'''
    doc = {'version': 1, 'a': {'b': 1}, 'c': 2}
    assert document.get_value(doc, ('a', 'b')) == 1
    assert document.get_value(doc, ('a', 'x')) is document.UNSET
    assert document.get_value(doc, ('c', 'b')) is document.UNSET


def test_with_value() -> None:
    '''Setting a value MUST create the sections leading to it, without modifying the original document.'''
    doc: document.Document = {'version': 1, 'a': 1}
    assert document.with_value(doc, ('b', 'c'), [1]) == {'version': 1, 'a': 1, 'b': {'c': [1]}}
    assert document.with_value(doc, ('a', 'c'), 2) == {'version': 1, 'a': {'c': 2}}
    assert doc == {'version': 1, 'a': 1}


def test_without_value() -> None:
    '''Removing a value MUST remove the sections left empty, without modifying the original document.'''
    doc: document.Document = {'version': 1, 'a': {'b': {'c': 1}}, 'd': {'e': 1, 'f': 2}}
    assert document.without_value(doc, ('a', 'b', 'c')) == {'version': 1, 'd': {'e': 1, 'f': 2}}
    assert document.without_value(doc, ('d', 'e')) == {'version': 1, 'a': {'b': {'c': 1}}, 'd': {'f': 2}}
    assert document.without_value(doc, ('x', 'y')) == doc
    assert document.without_value(doc, ('a',)) == {'version': 1, 'd': {'e': 1, 'f': 2}}
    assert doc == {'version': 1, 'a': {'b': {'c': 1}}, 'd': {'e': 1, 'f': 2}}


def test_validate(tmp_path: Path) -> None:
    '''Validation MUST describe each problem with its location.'''
    assert document.validate({'version': 1, 'logging': {'file': 'x.log'}}, tmp_path) == ()
    assert document.validate({'version': 1, 'logging': {'level': 'loud'}, 'bogus': 1}, tmp_path) == (
        "logging.level: Input should be 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL' or 'NONE'",
    )


@pytest.mark.parametrize(('kind', 'text', 'expected'), (
    (document.Kind.BOOL, ' Yes ', (True,)),
    (document.Kind.BOOL, 'off', (False,)),
    (document.Kind.BOOL, 'maybe', ('maybe',)),
    (document.Kind.LIST, 'a, b,,c ', (['a', 'b', 'c'],)),
    (document.Kind.LIST, '[a, "b,c"]', (['a', 'b,c'],)),
    (document.Kind.LIST, '[', ()),
    (document.Kind.TEXT, ' 123 ', (' 123 ',)),
    (document.Kind.VALUE, '64', (64, '64')),
    (document.Kind.VALUE, '64MiB', ('64MiB',)),
    (document.Kind.VALUE, 'null', ('null',)),
    (document.Kind.MAPPING, '{a: true}', ({'a': True},)),
    (document.Kind.MAPPING, 'null', ()),
))
def test_candidates(kind: document.Kind, text: str, expected: tuple[object, ...]) -> None:
    '''Input MUST be parsed according to the kind of the option, never producing `null`.'''
    option = document.Option(key='x', kind=kind, nullable=True, default=None)
    assert document.candidates(option, text) == expected


def test_candidates_choice() -> None:
    '''Choices MUST be matched ignoring case, and other input MUST be kept for validation to reject.'''
    option = document.Option(key='x', kind=document.Kind.CHOICE, nullable=False, default='A', choices=('Ab', 'CD'))
    assert document.candidates(option, ' ab') == ('Ab',)
    assert document.candidates(option, 'x') == ('x',)


@pytest.mark.parametrize('suffix', ('.yaml', '.yml', '.toml', '.json'))
def test_document_round_trip(tmp_path: Path, suffix: str) -> None:
    '''Documents MUST be saved in the format selected by the extension and load back unchanged.'''
    doc: document.Document = {'version': 1, 'logging': {'level': 'INFO'}, 'exclude-formats': {'rom': ['nds']}}
    path = tmp_path / f'config{suffix}'
    contents = document.save_document(path, doc, None)
    assert path.read_bytes() == contents
    assert document.load_document(path) == (doc, contents)
    assert load_config_file(path).logging.level == 'INFO'


def test_load_document_missing(tmp_path: Path) -> None:
    '''Missing files MUST load as a new document without contents.'''
    assert document.load_document(tmp_path / 'config.toml') == ({'version': 1}, None)


def test_load_document_empty(tmp_path: Path) -> None:
    '''Empty YAML files MUST load as a new document.'''
    (path := tmp_path / 'config.yaml').write_text('')
    assert document.load_document(path) == ({'version': 1}, b'')


@pytest.mark.parametrize(('name', 'text', 'message'), (
    ('config.ini', '', "unsupported configuration file extension '.ini'"),
    ('config.json', '[]', 'the configuration is not a mapping'),
    ('config.json', '{', 'Expecting property name'),
    ('config.toml', 'x = ', 'Invalid value'),
    ('config.yaml', '{', 'while parsing'),
    ('config.yaml', b'\xff', 'codec'),
))
def test_load_document_invalid(tmp_path: Path, name: str, text: str | bytes, message: str) -> None:
    '''Unreadable documents MUST raise `ConfigError`.'''
    path = tmp_path / name
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    with pytest.raises(ConfigError, match=message):
        document.load_document(path)


def test_load_document_directory(tmp_path: Path) -> None:
    '''Read errors MUST raise `ConfigError`.'''
    (path := tmp_path / 'config.yaml').mkdir()
    with pytest.raises(ConfigError):
        document.load_document(path)


def test_save_document_new(tmp_path: Path) -> None:
    '''New files MUST be created with their parent directories.'''
    path = tmp_path / 'a' / 'config.json'
    document.save_document(path, {'version': 1}, None)
    assert json.loads(path.read_text()) == {'version': 1}
    assert [x.name for x in path.parent.iterdir() if x != path] == [document.lock_path(path).name]


def test_save_document_new_mode(tmp_path: Path) -> None:
    '''New files MUST only be accessible by their owner.'''
    require_permissions(tmp_path)
    path = tmp_path / 'config.json'
    document.save_document(path, {'version': 1}, None)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_save_document_keeps_mode(tmp_path: Path) -> None:
    '''Existing files MUST keep their permissions.'''
    require_permissions(tmp_path)
    (path := tmp_path / 'config.yaml').write_bytes(b'version: 1\n')
    path.chmod(0o644)
    document.save_document(path, {'version': 1, 'dats': 'x'}, b'version: 1\n')
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert yaml.safe_load(path.read_text()) == {'version': 1, 'dats': 'x'}


def test_save_document_symlink(tmp_path: Path) -> None:
    '''A symbolic link MUST be kept, with the file it points to locked and updated in the format the link names.'''
    require_permissions(tmp_path)
    require_symlinks(tmp_path)
    (target := tmp_path / 'real' / 'settings.txt').parent.mkdir()
    target.write_bytes(b'version: 1\n')
    target.chmod(0o640)
    (link := tmp_path / 'config.yaml').symlink_to(target)
    document.save_document(link, {'version': 1, 'dats': 'x'}, b'version: 1\n')
    assert link.is_symlink()
    assert yaml.safe_load(target.read_text()) == {'version': 1, 'dats': 'x'}
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    # The lock is the one `frit config set` takes for the same file.
    assert sorted(x.name for x in target.parent.iterdir()) == [document.lock_path(target).name, 'settings.txt']
    assert sorted(x.name for x in tmp_path.iterdir()) == ['config.yaml', 'real']


def test_save_document_conflict(tmp_path: Path) -> None:
    '''Files changed since they were loaded MUST NOT be overwritten unless forced.'''
    (path := tmp_path / 'config.toml').write_bytes(b'version = 1\n')
    with pytest.raises(document.ConflictError):
        document.save_document(path, {'version': 1, 'dats': 'x'}, None)
    with pytest.raises(document.ConflictError):
        document.save_document(path, {'version': 1, 'dats': 'x'}, b'other')
    assert path.read_bytes() == b'version = 1\n'
    document.save_document(path, {'version': 1, 'dats': 'x'}, None, force=True)
    assert tomllib.loads(path.read_text()) == {'version': 1, 'dats': 'x'}


def test_save_document_locks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Saving MUST hold the lock on the lock file while the file is checked and replaced.'''
    path = tmp_path / 'config.yaml'
    held = []
    replace = document.replace_file

    def check(source: str, destination: Path) -> None:
        other = FileLock(document.lock_path(path))
        held.append(not other.acquire(blocking=False))
        replace(source, destination)

    monkeypatch.setattr(document, 'replace_file', check)
    document.save_document(path, {'version': 1}, None)
    assert held == [True]


def test_save_document_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failed saves MUST remove the temporary file and leave the file unchanged.'''
    (path := tmp_path / 'config.yaml').write_bytes(b'version: 1\n')

    def fail(source: str, destination: Path) -> None:
        raise OSError('failed')

    monkeypatch.setattr(document, 'replace_file', fail)
    with pytest.raises(OSError, match='failed'):
        document.save_document(path, {'version': 1, 'dats': 'x'}, b'version: 1\n')
    assert path.read_bytes() == b'version: 1\n'
    assert sorted(x.name for x in tmp_path.iterdir()) == sorted((path.name, document.lock_path(path).name))


def test_format() -> None:
    '''Values MUST be shown on a single line, truncated if they are long.'''
    assert setup_command._format(Path('a/b')) == str(Path('a/b'))
    assert setup_command._format(('a', 'b')) == '["a", "b"]'
    assert setup_command._format({'a': None}) == '{"a": null}'
    assert setup_command._format('x' * 100) == 'x' * 57 + '...'
    assert setup_command._format(document.Kind.TEXT) == 'TEXT'
    assert setup_command._format(frozendict({'a': 1})) == '{"a": 1}'


def test_default() -> None:
    '''Defaults MUST be shown as values, as unset for `null`, and as required for options without a default.'''
    option = document.Option(key='x', kind=document.Kind.VALUE, nullable=True, default=document.UNSET)
    assert setup_command._Editor._default(option) == 'required'
    assert setup_command._Editor._default(dataclasses.replace(option, default=None)) == 'unset'
    assert setup_command._Editor._default(dataclasses.replace(option, default=(1, 2))) == '[1, 2]'


def test_setup_command() -> None:
    '''The `config` group MUST expose the interactive editor directly as `setup`.'''
    result = CliRunner().invoke(CLI, ('config', '--help'))
    assert result.exit_code == 0, result.output
    assert '\n│ setup ' in result.output
    assert '\n  edit ' not in result.output
    result = CliRunner().invoke(CLI, ('config', 'setup', '--help'))
    assert result.exit_code == 0, result.output
    assert 'config setup [OPTIONS] [PATH]' in result.output


def test_edit_options(tmp_path: Path) -> None:
    '''Options MUST be set, kept, and reset from their menus, and the result MUST be saved on request.'''
    path = tmp_path / 'config.yaml'
    result = _run(
        path,
        TOP['logging'], LOGGING['level'], 'info', LOGGING['file'], 'logs/frit.log', LOGGING['file'], '', 'b',
        TOP['exclude-formats'], '1', 'GBA, nds', '2', 'ips', '2', '-', '3', '[ ]', 'b',
        TOP['cli'], '1', 'no', 'b',
        TOP['concurrency'], '1', '2', '2', 'many', '1', '2', 'b',
        TOP['dats'], '  [bold]dats[/bold]  ', 's', 'q',
    )
    assert result.exit_code == 0, result.output
    assert f'Editing {path} (new file)' in result.output
    assert '\nlogging.level\n  Lowest level of log messages to show' in result.output
    assert 'Enter one of DEBUG, INFO' in result.output
    assert 'concurrency.workers: Input should be a valid integer' in result.output
    assert f'Saved {path}' in result.output
    assert '[bold]dats[/bold]' in result.output
    assert '\x1b[' not in result.output
    assert yaml.safe_load(path.read_text()) == {
        'version': 1,
        'logging': {'level': 'INFO', 'file': 'logs/frit.log'},
        'exclude-formats': {'rom': ['GBA', 'nds'], 'container': []},
        'cli': {'autopatch': False},
        'concurrency': {'readers': 2},
        'dats': '  [bold]dats[/bold]  ',
    }
    assert load_config_file(path).logging.file == tmp_path / 'logs' / 'frit.log'


def test_edit_shows_values(tmp_path: Path) -> None:
    '''Menus MUST show set values, defaults, and which sections are set.'''
    (path := tmp_path / 'config.toml').write_text('version = 1\ndats = "dats"\n[logging]\nlevel = "INFO"\n')
    result = _run(path, TOP['logging'], 'b', 'q')
    assert result.exit_code == 0, result.output
    output = '\n'.join(line.rstrip() for line in result.output.splitlines())
    assert f'{TOP["dats"]}) dats = dats\n' in output
    assert f'{TOP["logging"]}) logging/ (set)\n' in output
    assert f'{TOP["mcp"]}) mcp/\n' in output
    assert f'{TOP["plugins"]}) plugins/\n' in output
    assert f'{LOGGING["file"]}) file = unset (default)\n' in output
    assert f'{LOGGING["level"]}) level = INFO\n' in output
    assert 'Please select one of the available options' not in result.output


def test_edit_unknown_choice(tmp_path: Path) -> None:
    '''Unknown menu choices MUST be reported and asked for again.'''
    result = _run(tmp_path / 'config.yaml', 'x', '0', '99', 'b', ' Q ')
    assert result.exit_code == 0, result.output
    assert result.output.count('Please select one of the available options') == 4


def test_edit_quit_unsaved(tmp_path: Path) -> None:
    '''Quitting with unsaved changes MUST ask for confirmation, and MUST NOT save them.'''
    path = tmp_path / 'config.yaml'
    result = _run(path, TOP['dats'], 'x', 'q', 'no', 'q', 'YES')
    assert result.exit_code == 0, result.output
    assert result.output.count('Discard unsaved changes?') == 2
    assert not path.exists()


def test_edit_same_value(tmp_path: Path) -> None:
    '''Entering the current value MUST NOT count as a change.'''
    (path := tmp_path / 'config.yaml').write_text('version: 1\ndats: x\n')
    result = _run(path, TOP['dats'], 'x', 'q')
    assert result.exit_code == 0, result.output
    assert '(modified)' not in result.output


def test_edit_reset_section(tmp_path: Path) -> None:
    '''Resetting a section MUST ask for confirmation, and remove all of its options.'''
    (path := tmp_path / 'config.yaml').write_text('version: 1\nlogging:\n  level: INFO\n')
    result = _run(path, TOP['logging'], 'r', 'n', 'r', 'y', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(path.read_text()) == {'version': 1}


def test_edit_optional_section(tmp_path: Path) -> None:
    '''Optional sections MUST be created when one of their options is set.'''
    path = tmp_path / 'config.json'
    result = _run(path, TOP['mcp'], MCP['max-cat-size'], '1MiB', 'b', 's', 'q')
    assert result.exit_code == 0, result.output
    assert json.loads(path.read_text()) == {'version': 1, 'mcp': {'max-cat-size': '1MiB'}}


def test_edit_invalid_file(tmp_path: Path) -> None:
    '''Invalid files MUST be reported when opened, and MUST NOT be saved until they are fixed.'''
    (path := tmp_path / 'config.yaml').write_text('version: 1\ndats: [1]\n')
    result = _run(path, 's', TOP['dats'], 'x', 's', 'q')
    assert result.exit_code == 0, result.output
    assert 'The configuration is not valid, and must be fixed before it can be saved:\ndats:' in result.output
    assert 'The configuration is not valid and was not saved:\ndats:' in result.output
    assert yaml.safe_load(path.read_text()) == {'version': 1, 'dats': 'x'}


def test_edit_invalid_config_file(tmp_path: Path) -> None:
    '''Invalid files given with `--config-file` MUST be opened, so that they can be fixed.'''
    (path := tmp_path / 'config.yaml').write_text('version: 1\ndats: [1]\n')
    result = _run(None, TOP['dats'], 'x', 's', 'q', args=('-c', str(path)))
    assert result.exit_code == 0, result.output
    assert 'The configuration is not valid, and must be fixed before it can be saved:\ndats:' in result.output
    assert yaml.safe_load(path.read_text()) == {'version': 1, 'dats': 'x'}


@pytest.mark.parametrize(('answer', 'saved'), (('n', False), ('y', True)))
def test_edit_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, saved: bool) -> None:
    '''Files changed by something else MUST only be overwritten when confirmed.'''
    path = tmp_path / 'config.yaml'
    save = document.save_document

    def change_first(path: Path, doc: document.Document, expected: bytes | None, *, force: bool = False) -> bytes:
        if not path.exists():
            path.write_text('version: 1\n')
        return save(path, doc, expected, force=force)

    monkeypatch.setattr(setup_command, 'save_document', change_first)
    result = _run(path, TOP['dats'], 'x', 's', answer, 'q', 'y')
    assert result.exit_code == 0, result.output
    assert 'was changed by something else since it was loaded. Overwrite it?' in ' '.join(result.output.split())
    assert yaml.safe_load(path.read_text()) == ({'version': 1, 'dats': 'x'} if saved else {'version': 1})


def test_edit_save_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors while saving MUST be reported without leaving the editor.'''
    def fail(path: Path, doc: document.Document, expected: bytes | None) -> bytes:
        raise OSError('disk full')

    monkeypatch.setattr(setup_command, 'save_document', fail)
    result = _run(tmp_path / 'config.yaml', TOP['dats'], 'x', 's', 'q', 'y')
    assert result.exit_code == 0, result.output
    assert 'disk full' in result.output


def test_edit_unsupported_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files in unsupported formats MUST be reported as errors.'''
    path = tmp_path / 'config.ini'
    message = "unsupported configuration file extension '.ini'"
    # Leave room for the path prefix and the Rich panel borders and padding.
    monkeypatch.setenv('COLUMNS', str(len(f'{path}: {message}') + 20))
    result = _run(path)
    assert result.exit_code == 1
    assert message in result.output


def test_default_path(tmp_path: Path, config_home: Path) -> None:
    '''Without a path, the file given with `--config-file`, then the file found, then a new `config.yaml` MUST be edited.'''
    result = _run(None, 'q')
    assert f'Editing {config_home / "config.yaml"} (new file)' in result.output

    (found := config_home / 'config.toml').write_text('version = 1\n')
    result = _run(None, 'q')
    assert f'Editing {found}\n' in result.output

    (given := tmp_path / 'other.json').write_text('{"version": 1}')
    result = _run(None, 'q', args=('-c', str(given)))
    assert f'Editing {given}\n' in result.output

    assert setup_command.default_path() == found


def test_standalone(config_home: Path) -> None:
    '''The `setup` command MUST work when invoked without its parent groups.'''
    result = CliRunner().invoke(setup_command.setup, (), input='q\n')
    assert result.exit_code == 0, result.output
    assert f'Editing {config_home / "config.yaml"} (new file)' in result.output
