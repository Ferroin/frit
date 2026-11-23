# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Menu-driven interactive editor for configuration files.

Each section of the configuration is shown as a numbered menu of its options and subsections, along with their current
values, or their defaults when they are not set. Changes are validated as they are made, and are only written to the
file when they are saved.
'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import json

import click

lazy from frit.config import Config, ConfigError, config_dir, find_config_file

lazy from ._document import (
    UNSET,
    ConflictError,
    Document,
    KeyPath,
    Kind,
    Option,
    candidates,
    get_value,
    load_document,
    options,
    save_document,
    validate,
    with_value,
    without_value,
)
lazy from ...util import CONFIG_FILE_KEY

if TYPE_CHECKING:
    from typing import Final, Self

    from pydantic import BaseModel

#: Name of the configuration file created when no configuration file exists.
DEFAULT_FILE_NAME: Final = 'config.yaml'

#: Largest number of characters of a value shown in a menu.
_MAX_VALUE_WIDTH: Final = 60


class _Quit(Exception):
    '''Raised to leave the editor from any menu.'''


def _format(value: object) -> str:
    '''Format a configuration value for display in a single line.'''
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, tuple):
        value = list(value)
    text = json.dumps(value, default=str) if not isinstance(value, str) else value
    return text if len(text) <= _MAX_VALUE_WIDTH else f'{text[:_MAX_VALUE_WIDTH - 3]}...'


class _Editor:
    '''State of an editing session for the configuration file at `path`.'''
    __slots__ = ('_contents', '_doc', '_modified', '_path')

    def __init__(self: Self, path: Path) -> None:
        self._path = path
        self._doc, self._contents = load_document(path)
        self._modified = False

    def run(self: Self) -> None:
        '''Run the editor until the user quits.'''
        click.echo(f'Editing {self._path}' + ('' if self._contents is not None else ' (new file)'))
        if (error := validate(self._doc, self._path.parent)) is not None:
            click.echo(f'The configuration is not valid, and must be fixed before it can be saved:\n{error}', err=True)

        try:
            self._section((), Config)
        except _Quit:
            pass

    def _apply(self: Self, doc: Document) -> bool:
        '''Replace the document with `doc` if it is valid, reporting the problems otherwise, and return whether it was.'''
        if (error := validate(doc, self._path.parent)) is not None:
            click.echo(f'Invalid value:\n{error}', err=True)
            return False
        self._doc = doc
        self._modified = True
        return True

    def _choose(self: Self, title: str, items: list[str], commands: dict[str, str]) -> str:
        '''Show a menu of numbered `items` and lettered `commands`, and return the chosen number or letter.'''
        click.echo(f'\n{title}{" (modified)" if self._modified else ""}')
        for number, item in enumerate(items, 1):
            click.echo(f'  {number:>2}) {item}')
        click.echo('  ' + '  '.join(f'{letter}) {name}' for letter, name in commands.items()))

        while True:
            choice = click.prompt('Choice', prompt_suffix='> ').strip().lower()
            if choice in commands or (choice.isdecimal() and 1 <= int(choice) <= len(items)):
                return choice
            click.echo(f'Unknown choice: {choice}', err=True)

    def _common(self: Self, choice: str) -> bool:
        '''Handle the commands available in every menu, and return whether `choice` was one of them.'''
        match choice:
            case 's':
                self._save()
            case 'q':
                if not self._modified or click.confirm('Discard unsaved changes?', default=False):
                    raise _Quit
            case _:
                return False
        return True

    def _describe(self: Self, path: KeyPath, option: Option) -> str:
        value = get_value(self._doc, path)
        if option.kind is Kind.SECTION:
            return f'{option.key}/' + ('' if value is UNSET else ' (set)')
        if value is UNSET:
            default = 'unset' if option.default is None or option.default is UNSET else _format(option.default)
            return f'{option.key} = {default} (default)'
        return f'{option.key} = {_format(value)}'

    def _section(self: Self, path: KeyPath, model: type[BaseModel]) -> None:
        '''Show the menu of the section at `path`, described by `model`, until the user goes back.'''
        summary = next(iter((model.__doc__ or '').strip().splitlines()), '')
        title = ': '.join(filter(None, ('.'.join(path) or 'frit configuration', summary)))
        section_options = options(model)
        commands = {'s': 'save', 'q': 'quit'} if not path else {'r': 'reset section', 'b': 'back', 's': 'save', 'q': 'quit'}

        while True:
            items = [self._describe((*path, x.key), x) for x in section_options]
            choice = self._choose(title, items, commands)
            if self._common(choice):
                continue
            if choice == 'b':
                return
            if choice == 'r':
                if click.confirm(f'Remove every option of {".".join(path)} from the file?', default=False):
                    self._apply(without_value(self._doc, path))
                continue

            option = section_options[int(choice) - 1]
            option_path = (*path, option.key)
            match option.kind:
                case Kind.SECTION:
                    self._section(option_path, option.model or Config)
                case Kind.MAPPING:
                    self._mapping(option_path, option)
                case _:
                    self._edit(option_path, option)

    def _edit(self: Self, path: KeyPath, option: Option) -> None:
        '''Prompt for a new value of the option at `path`.'''
        match option.kind:
            case Kind.BOOL:
                hint = 'true or false'
            case Kind.CHOICE:
                hint = f'one of {", ".join(option.choices)}'
            case Kind.LIST:
                hint = 'comma-separated values, or [] for none'
            case Kind.TEXT:
                hint = 'text, taken literally'
            case _:
                hint = 'a value'
        click.echo(f'{".".join(path)}: enter {hint}, "-" to reset to the default, or nothing to keep the current value.')
        self._prompt_value(path, option)

    def _prompt_value(self: Self, path: KeyPath, option: Option) -> None:
        current = get_value(self._doc, path)
        text = click.prompt('Value', default='' if current is UNSET else _format(current), show_default=current is not UNSET)
        if current is not UNSET and text == _format(current) or not text.strip():
            return
        if text.strip() == '-':
            self._apply(without_value(self._doc, path))
            return

        values = candidates(option, text)
        docs = [with_value(self._doc, path, x) for x in values]
        if valid := next((x for x in docs if validate(x, self._path.parent) is None), None):
            self._apply(valid)
        elif docs:
            self._apply(docs[0])
        else:
            click.echo(f'Invalid value: {text}', err=True)

    def _mapping(self: Self, path: KeyPath, option: Option) -> None:
        '''Show the menu of the entries of the mapping at `path` until the user goes back.'''
        title = '.'.join(path)
        entry = Option(key='', kind=Kind.MAPPING, nullable=False, default=UNSET)
        commands = {'a': 'add', 'b': 'back', 's': 'save', 'q': 'quit'}

        while True:
            value = get_value(self._doc, path)
            entries = dict(value) if isinstance(value, dict) else {}
            choice = self._choose(title, [f'{key} = {_format(x)}' for key, x in entries.items()], commands)
            if self._common(choice):
                continue
            if choice == 'b':
                return
            if choice == 'a':
                key = click.prompt('Key (nothing to cancel)', default='', show_default=False).strip()
                if not key:
                    continue
                if key in entries:
                    click.echo(f'{key} is already set; select it to change it.', err=True)
                    continue
            else:
                key = list(entries)[int(choice) - 1]
            click.echo(f'{title}.{key}: enter a YAML value, "-" to remove it, or nothing to keep the current value.')
            self._prompt_value((*path, key), entry)

    def _save(self: Self) -> None:
        if (error := validate(self._doc, self._path.parent)) is not None:
            click.echo(f'The configuration is not valid and was not saved:\n{error}', err=True)
            return
        try:
            self._contents = save_document(self._path, self._doc, self._contents)
        except ConflictError:
            if not click.confirm(f'{self._path} was changed by something else since it was loaded. Overwrite it?',
                                 default=False):
                return
            self._contents = save_document(self._path, self._doc, self._contents, force=True)
        except OSError as e:
            click.echo(f'Could not save {self._path}: {e}', err=True)
            return
        self._modified = False
        click.echo(f'Saved {self._path}')


def default_path() -> Path:
    '''Return the configuration file edited when no path is given.

    This is the file given with `--config-file`, or the one that would be loaded from the user configuration directory,
    or a new `config.yaml` in that directory if there is none.
    '''
    ctx = click.get_current_context(silent=True)
    given = None if ctx is None else ctx.meta.get(CONFIG_FILE_KEY)
    if given is not None:
        return Path(given)
    return find_config_file() or config_dir() / DEFAULT_FILE_NAME


@click.command(name='menu')
@click.argument('path', required=False, type=click.Path(dir_okay=False, path_type=Path))
def menu(path: Path | None) -> None:
    '''Edit a configuration file interactively with menus.

    PATH defaults to the file given with --config-file, then the file that would be loaded from the user configuration
    directory, and then a new config.yaml in that directory. Its extension selects the file format. Comments and
    formatting in the file are not preserved.
    '''
    try:
        _Editor(default_path() if path is None else path).run()
    except ConfigError as e:
        raise click.ClickException(str(e)) from e
