# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Menu-driven interactive editor for configuration files.

Each section of the configuration is shown as a numbered menu of its options and subsections, along with their current
values, or their defaults when they are not set, and their descriptions. The `plugins` section lists the plugin modules
that are loaded by default, advertised by installed distributions, or listed in the file, with a menu for each module
listing its plugins, and a menu for each plugin listing its options. Changes are validated as they are made, and are only
written to the file when they are saved.
'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import json
lazy import os
lazy import sys

lazy from collections.abc import Mapping
lazy from enum import Enum

import rich_click as click

from rich.prompt import Confirm, Prompt
lazy from rich.console import Console
lazy from rich.table import Table
lazy from rich.text import Text, TextType

from frit.config import CONFIG_FILE_NAMES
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
    summary,
    validate,
    with_value,
    without_value,
)
lazy from ._plugins import State, describe_module, describe_modules, module_state, plugin_errors, plugin_options, plugin_state
lazy from ..._status import awaiting_input
lazy from ...util import CONFIG_FILE_KEY, CLIError, ExitStatus

if TYPE_CHECKING:
    from typing import Final, Self, TextIO

    from pydantic import BaseModel

#: Name of the configuration file created when no configuration file exists.
DEFAULT_FILE_NAME: Final = CONFIG_FILE_NAMES[0]

#: Largest number of characters of a value shown in a menu.
_MAX_VALUE_WIDTH: Final = 60
#: Key of the `plugins` section in configuration files.
_PLUGINS: Final = 'plugins'
#: Shown in place of the values of secret options.
_SECRET: Final = '<hidden>'
#: Commands available in every menu but the top-level one.
_NAVIGATION: Final = frozendict({'b': 'back', 's': 'save', 'q': 'quit'})


class _Quit(BaseException):
    '''Raised to leave the editor from any menu.

       This does not derive from Exception, so that code handling errors does
       not handle it as one.'''


class _Prompt(Prompt):
    '''Report that the invocation is waiting for input while prompting.'''

    __slots__ = ()

    @classmethod
    def get_input(cls: type[Self], console: Console, prompt: TextType, password: bool, stream: TextIO | None = None) -> str:
        with awaiting_input(secret=password):
            return super().get_input(console, prompt, password, stream)


class _ValuePrompt(_Prompt):
    '''Preserve whitespace in values entered literally.'''

    __slots__ = ()

    def process_response(self: Self, value: str) -> str:
        return value


class _Confirm(Confirm):
    '''Accept full words as well as the displayed confirmation shortcuts.'''

    __slots__ = ()

    @classmethod
    def get_input(cls: type[Self], console: Console, prompt: TextType, password: bool, stream: TextIO | None = None) -> str:
        with awaiting_input(secret=password):
            return super().get_input(console, prompt, password, stream)

    def process_response(self: Self, value: str) -> bool:
        value = value.strip().lower()
        return super().process_response({'yes': 'y', 'no': 'n'}.get(value, value))


def _format(value: object, *, abbreviate: bool = True) -> str:
    '''Format a configuration value for display in a single line.'''
    if isinstance(value, Enum):
        value = value.name
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, tuple):
        value = list(value)
    if isinstance(value, Mapping) and not isinstance(value, dict):
        value = dict(value)
    text = json.dumps(value, default=str) if not isinstance(value, str) else value
    return text if not abbreviate or len(text) <= _MAX_VALUE_WIDTH else f'{text[:_MAX_VALUE_WIDTH - 3]}...'


def _console(stream: TextIO) -> Console:
    '''Use terminal styling only when the destination supports it.'''
    return Console(
        file=stream,
        color_system='auto' if stream.isatty() and not os.environ.get('NO_COLOR') else None,
        markup=False, highlight=False, emoji=False,
    )


class _Editor:
    '''State of an editing session for the configuration file at `path`.

    Instances are only meant to be used from one thread at a time.
    '''
    __slots__ = ('_console', '_contents', '_doc', '_errors', '_modified', '_modules', '_path')

    def __init__(self: Self, path: Path) -> None:
        self._console = _console(sys.stdout)
        self._errors = _console(sys.stderr)
        self._path = path
        self._doc, self._contents = load_document(path)
        self._modified = False
        plugins = self._doc.get(_PLUGINS)
        self._modules = describe_modules(plugins if isinstance(plugins, dict) else ())

    def run(self: Self) -> None:
        '''Run the editor until the user quits.'''
        self._console.print(f'Editing {self._path}' + ('' if self._contents is not None else ' (new file)'), soft_wrap=True)
        if errors := self._validate(self._doc):
            self._error('The configuration is not valid, and must be fixed before it can be saved:', *errors)

        try:
            self._section((), Config)
        except _Quit:
            pass

    def _error(self: Self, message: str, *details: str) -> None:
        self._errors.print(Text(message, style='bold red'), *map(Text, details), sep='\n', soft_wrap=True)

    def _confirm(self: Self, question: str) -> bool:
        return _Confirm.ask(Text(question, style='prompt'), default=False, console=self._console)

    def _validate(self: Self, doc: Document) -> tuple[str, ...]:
        return (*validate(doc, self._path.parent), *plugin_errors(doc, self._modules))

    def _new_errors(self: Self, doc: Document) -> list[str]:
        '''Return the problems of `doc` that the current document does not have.'''
        current = set(self._validate(self._doc))
        return [x for x in self._validate(doc) if x not in current]

    def _apply(self: Self, doc: Document) -> bool:
        '''Replace the document with `doc` unless it has new problems, reporting them instead, and return whether it was.

        Changes are accepted when they do not add problems, so that invalid files can be fixed one problem at a time.
        '''
        if errors := self._new_errors(doc):
            self._error('Invalid value:', *errors)
            return False
        self._doc = doc
        self._modified = True
        return True

    def _choose(
            self: Self,
            title: str,
            items: list[tuple[str, str]],
            commands: Mapping[str, str],
            info: str = '',
            ) -> str:
        '''Show a menu and return the chosen number or letter.

        The menu shows `title`, then `info` if it is not empty, then the numbered `items`, each of which is a line of text
        and a description shown below it if it is not empty, and then the lettered `commands`.
        '''
        heading = Text(title, style='bold cyan')
        if self._modified:
            heading.append(' (modified)', style='yellow')
        self._console.print()
        self._console.print(heading)
        if info:
            self._console.print(info, style='dim')
        table = Table.grid(padding=(0, 1))
        table.add_column(justify='right', style='bold cyan', no_wrap=True)
        table.add_column()
        for number, (text, description) in enumerate(items, 1):
            item = Text(text)
            if description:
                item.append('\n' + summary(description), style='dim')
            table.add_row(f'{number})', item)
        if items:
            self._console.print(table)

        actions = Text()
        for letter, name in commands.items():
            actions.append(f'  {letter})', style='bold cyan').append(f' {name}')
        self._console.print(actions)
        choices = [*map(str, range(1, len(items) + 1)), *commands]
        return _Prompt.ask('Choice', choices=choices, case_sensitive=False, show_choices=False, console=self._console)

    def _common(self: Self, choice: str) -> bool:
        '''Handle the commands available in every menu, and return whether `choice` was one of them.'''
        match choice:
            case 's':
                self._save()
            case 'q':
                if not self._modified or self._confirm('Discard unsaved changes?'):
                    raise _Quit
            case _:
                return False
        return True

    def _describe(self: Self, path: KeyPath, option: Option) -> tuple[str, str]:
        value = get_value(self._doc, path)
        if option.kind is Kind.SECTION or path == (_PLUGINS,):
            return f'{option.key}/' + ('' if value is UNSET else ' (set)'), option.description
        if value is UNSET:
            return f'{option.key} = {self._default(option)} (default)', option.description
        return f'{option.key} = {_SECRET if option.secret else _format(value)}', option.description

    @staticmethod
    def _default(option: Option) -> str:
        if option.default is UNSET:
            return 'required'
        return 'unset' if option.default is None else _format(option.default)

    def _section(self: Self, path: KeyPath, model: type[BaseModel], description: str = '') -> None:
        '''Show the menu of the section at `path`, whose options are described by `model`, until the user goes back.'''
        title = ': '.join(filter(None, ('.'.join(path) or 'frit configuration', summary(description))))
        commands = {'s': 'save', 'q': 'quit'} if not path else {'r': 'reset section', **_NAVIGATION}

        while True:
            section_options = options(model, get_value(self._doc, path))
            items = [self._describe((*path, x.key), x) for x in section_options]
            choice = self._choose(title, items, commands)
            if self._common(choice):
                continue
            if choice == 'b':
                return
            if choice == 'r':
                if self._confirm(f'Remove every option of {".".join(path)} from the file?'):
                    self._apply(without_value(self._doc, path))
                continue

            option = section_options[int(choice) - 1]
            option_path = (*path, option.key)
            if option.kind is Kind.SECTION:
                self._section(option_path, option.model or Config, option.description)
            elif option_path == (_PLUGINS,):
                self._plugins()
            else:
                self._edit(option_path, option)

    def _edit(self: Self, path: KeyPath, option: Option) -> None:
        '''Describe the option at `path` and prompt for a new value for it.'''
        match option.kind:
            case Kind.BOOL:
                hint = 'true or false'
            case Kind.CHOICE:
                hint = f'one of {", ".join(option.choices)}'
            case Kind.LIST:
                hint = 'comma-separated values, or [] for none'
            case Kind.MAPPING:
                hint = 'a YAML mapping, such as {key: value}'
            case Kind.TEXT:
                hint = 'text, taken literally'
            case _:
                hint = 'a value'
        self._console.print()
        self._console.print('.'.join(path), style='bold cyan')
        if option.description:
            self._console.print('  ' + '\n\n  '.join(' '.join(x.split()) for x in option.description.strip().split('\n\n')))
        self._console.print(f'  Default: {self._default(option)}')
        self._console.print(f'Enter {hint}, "-" to reset to the default, or nothing to keep the current value.')
        self._prompt_value(path, option)

    def _prompt_value(self: Self, path: KeyPath, option: Option) -> None:
        current = get_value(self._doc, path)
        if current is not UNSET and not option.secret:
            self._console.print(f'  Current: {_format(current)}')
        prompt = 'Value (hidden)' if option.secret else 'Value'
        # Redirected input has no terminal echo and must be read from stdin.
        text = _ValuePrompt.ask(prompt, console=self._console, password=option.secret and sys.stdin.isatty())
        if not text.strip() or (current is not UNSET and text == _format(current, abbreviate=False)):
            return
        if text.strip() == '-':
            self._apply(without_value(self._doc, path))
            return

        docs = [with_value(self._doc, path, x) for x in candidates(option, text)]
        if valid := next((x for x in docs if not self._new_errors(x)), None):
            self._apply(valid)
        elif docs:
            self._apply(docs[0])
        else:
            self._error('Invalid value' if option.secret else f'Invalid value: {text}')

    def _plugins(self: Self) -> None:
        '''Show the menu of plugin modules until the user goes back.'''
        commands = {'a': 'add module', **_NAVIGATION}
        info = '  Modules that are not listed in the file are loaded if they are installed.'

        while True:
            modules = list(self._modules)
            items = [self._describe_module(x) for x in modules]
            choice = self._choose(f'{_PLUGINS}: plugin modules and their plugins', items, commands, info)
            if self._common(choice):
                continue
            if choice == 'b':
                return
            if choice == 'a':
                module = _Prompt.ask('Module name (nothing to cancel)', console=self._console).strip()
                if not module:
                    continue
                if module not in self._modules:
                    description = describe_module(module)
                    if description.error is not None and not self._confirm(
                            f'{module} {description.error}, and frit fails to start while it is listed. Add it anyway?'):
                        continue
                    self._modules[module] = description
            else:
                module = modules[int(choice) - 1]
            self._module(module)

    def _configured(self: Self, module: str) -> list[str]:
        '''Return the IDs of the plugins of `module` that have settings.'''
        value = get_value(self._doc, (_PLUGINS, module))
        return list(value) if isinstance(value, dict) else []

    def _state(self: Self, module: str, plugin_id: str | None = None) -> str:
        '''Describe whether `module`, or its plugin `plugin_id`, is enabled.'''
        state = module_state(self._doc, module) if plugin_id is None else plugin_state(self._doc, module, plugin_id)
        if state is State.DEFAULT and not self._modules[module].available:
            return 'not loaded (not listed)'
        return str(state.value)

    def _describe_module(self: Self, module: str) -> tuple[str, str]:
        description = self._modules[module]
        if description.error is not None:
            return f'{module} = {self._state(module)}', f'This module {description.error}.'
        return f'{module} = {self._state(module)}', f'{description.name} {description.version}'

    def _module(self: Self, module: str) -> None:
        '''Show the menu of the plugins of `module` until the user goes back.'''
        description = self._modules[module]
        path = (_PLUGINS, module)
        commands = {'e': 'enable', 'd': 'disable', 'r': 'reset', **({'a': 'add plugin'} if description.error else {}), **_NAVIGATION}
        title = f'{".".join(path)}: ' + (f'{description.name} {description.version}' if description.error is None else
                                          f'this module {description.error}')

        while True:
            plugin_ids = [*description.plugins, *(x for x in self._configured(module) if x not in description.plugins)]
            items = [self._describe_plugin(module, x) for x in plugin_ids]
            choice = self._choose(title, items, commands, f'  Module: {self._state(module)}')
            if self._common(choice):
                continue
            match choice:
                case 'b':
                    return
                case 'e':
                    if module_state(self._doc, module) is not State.CONFIGURED:
                        self._apply(with_value(self._doc, path, True))
                case 'd':
                    if module_state(self._doc, module) is not State.CONFIGURED or self._confirm(
                            f'Disabling {module} removes the settings of its plugins. Continue?'):
                        self._apply(with_value(self._doc, path, False))
                case 'r':
                    self._apply(without_value(self._doc, path))
                case 'a':
                    plugin_id = _Prompt.ask('Plugin ID (nothing to cancel)', console=self._console).strip()
                    if plugin_id:
                        self._plugin(module, plugin_id)
                case _:
                    self._plugin(module, plugin_ids[int(choice) - 1])

    def _describe_plugin(self: Self, module: str, plugin_id: str) -> tuple[str, str]:
        plugin = self._modules[module].plugins.get(plugin_id)
        state = self._state(module, plugin_id)
        if plugin is None:
            return f'{plugin_id} = {state}', 'Not provided by the module.'
        return f'{plugin_id} = {state}', plugin.name + ('' if plugin_options(plugin) else ' (no options)')

    def _plugin(self: Self, module: str, plugin_id: str) -> None:
        '''Show the menu of the options of the plugin `plugin_id` of `module` until the user goes back.'''
        plugin = self._modules[module].plugins.get(plugin_id)
        if plugin is None:
            # The options of plugins that are not provided by their module are not known, so their settings are entered as YAML.
            option = Option(key=plugin_id, kind=Kind.MAPPING, nullable=True, default=True,
                            description='The module does not provide this plugin, so its options are not known.')
            self._edit((_PLUGINS, module, plugin_id), option)
            return

        path = (_PLUGINS, module, plugin_id)
        commands = {'e': 'enable', 'd': 'disable', 'r': 'reset', **_NAVIGATION}
        title = f'{".".join(path)}: {plugin.name}'

        while True:
            state = plugin_state(self._doc, module, plugin_id)
            info = f'  Plugin: {self._state(module, plugin_id)}'
            if plugin_options(plugin) and state in (State.DISABLED, State.MODULE_DISABLED):
                info += '\n  Setting an option enables the plugin' + (' and its module.' if state is State.MODULE_DISABLED else '.')
            items = [self._describe((*path, x.key), x) for x in plugin_options(plugin)]
            choice = self._choose(title, items, commands, info)
            if self._common(choice):
                continue
            match choice:
                case 'b':
                    return
                case 'e':
                    if state is not State.CONFIGURED:
                        self._apply(with_value(self._doc, path, True))
                case 'd':
                    if state is State.MODULE_DISABLED:
                        self._error(f'{module} is disabled, so all of its plugins are.')
                    elif state is not State.CONFIGURED or self._confirm(
                            f'Disabling {plugin_id} removes its options. Continue?'):
                        self._apply(with_value(self._doc, path, False))
                case 'r':
                    self._apply(without_value(self._doc, path))
                case _:
                    option = plugin_options(plugin)[int(choice) - 1]
                    self._edit((*path, option.key), option)

    def _save(self: Self) -> None:
        if errors := self._validate(self._doc):
            self._error('The configuration is not valid and was not saved:', *errors)
            return
        try:
            self._contents = save_document(self._path, self._doc, self._contents)
        except ConflictError:
            if not self._confirm(f'{self._path} was changed by something else since it was loaded. Overwrite it?'):
                return
            self._contents = save_document(self._path, self._doc, self._contents, force=True)
        except OSError as e:
            self._error(f'Could not save {self._path}: {e}')
            return
        self._modified = False
        self._console.print(f'Saved {self._path}', soft_wrap=True)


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


@click.command(name='setup')
@click.argument('path', required=False, type=click.Path(dir_okay=False, path_type=Path))
def setup(path: Path | None) -> None:
    '''Edit a configuration file interactively with menus.

    PATH defaults to the file given with --config-file, then the file that would be loaded from the user configuration
    directory, and then a new config.yaml in that directory. Its extension selects the file format. Comments and
    formatting in the file are not preserved.
    '''
    try:
        _Editor(default_path() if path is None else path).run()
    except ConfigError as e:
        raise CLIError(str(e), ExitStatus.BAD_CONFIGURATION) from e
