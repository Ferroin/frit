# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Checks that the exceptions and warnings of every package follow the conventions of FRITException and FRITWarning.'''

import ast

from concurrent.futures import CancelledError
from importlib import import_module
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final
lazy import pickle

import pytest

from frit.config.keys import ConfigKeyError
from frit.config.loader import ConfigError
from frit.core.dat.write import WriteReport
from frit.core.types.exceptions import FRITException
from frit.core.types.warnings import FRITWarning
from frit.frontend._common.dat_load import DatabaseProblem
from frit.frontend._common.scan import ScanFailure
from frit.frontend._common.selection import SkipReason
from frit.frontend.cli.util import CLIError, ExitStatus

if TYPE_CHECKING:
    from collections.abc import Iterator

_PACKAGES: Final = Path(__file__).resolve().parents[2] / 'packages'
_ROOTS: Final = tuple(_PACKAGES / name for name in (
    'frit-core', 'frit-config', 'frit-frontend-common', 'frit-frontend-cli', 'frit-frontend-mcp',
))

# The arguments for creating exceptions that take more than a message.
_ARGUMENTS: Final = frozendict({
    'frit.core.dat.plugin.DatabaseParseError': ('message', ()),
    'frit.core.dat.retroachievements.api._RateLimited': ('30',),
    'frit.core.dat.write.DATWriteLossError': (WriteReport(format='xml', name='Test', entries=1),),
    'frit.core.plugin.PluginReloadError': (frozendict({('module', 'plugin'): 'reason'}),),
    'frit.core.rom.header.exceptions.HeaderValidationError': ('header', 'field', 'detail'),
    'frit.frontend.cli._databases.DatabaseFailure': ('message', ExitStatus.BAD_DAT),
    'frit.frontend.cli.util.CLIError': ('message', ExitStatus.BAD_ROM),
    'frit.frontend._common.dat_load.DatabaseUnavailable': ('test-db', DatabaseProblem.NOT_PARSED),
    'frit.frontend._common.output_path.UnsafePath': ('message', SkipReason.CLASH),
    'frit.frontend._common.plan._GameClash': (PurePosixPath('game/file.bin'), 1),
    'frit.frontend._common.scan.FormatChoiceRequired': (('first', 'second'),),
    'frit.frontend._common.scan.RunCancelled': ((ScanFailure(path=Path('file.bin'), error='broken'),),),
    'frit.frontend._common.selection.DatChanged': (Path('test.dat'),),
})


# Exceptions that only leave nested functions, and never reach code outside of their module.
_CONTROL_FLOW: Final = frozenset({'frit.frontend.cli.config.setup._Quit'})


def _sources() -> Iterator[tuple[str, ast.Module]]:
    '''Yield the name and syntax tree of every module.'''
    for root in _ROOTS:
        for path in sorted((root / 'frit').rglob('*.py')):
            name = '.'.join(path.relative_to(root).with_suffix('').parts).removesuffix('.__init__')
            yield name, ast.parse(path.read_text(encoding='utf-8'))


_SOURCES: Final = tuple(_sources())


def _classes() -> Iterator[type[BaseException]]:
    '''Yield every exception and warning class defined at the top level of a module.'''
    for name, tree in _SOURCES:
        names = [node.name for node in tree.body if isinstance(node, ast.ClassDef) and node.bases]

        if names:
            try:
                module = import_module(name)
            except ImportError:
                # Only modules for optional dependencies and other platforms cannot be imported.
                continue

            yield from (
                value for value in map(lambda x: getattr(module, x, None), names)
                if isinstance(value, type) and issubclass(value, BaseException)
            )


_CLASSES: Final = tuple(_classes())


def _name(value: type) -> str:
    return f'{value.__module__}.{value.__qualname__}'


def _called(node: ast.AST | None) -> str | None:
    '''Return the last component of the name of a class that is used directly or called.'''
    target = node.func if isinstance(node, ast.Call) else node

    if isinstance(target, ast.Attribute):
        return target.attr

    return target.id if isinstance(target, ast.Name) else None


def test_classes_found() -> None:
    '''The checks MUST cover the classes of every package.'''
    assert {value.__module__.split('.')[1] for value in _CLASSES} >= {'core', 'config', 'frontend'}


@pytest.mark.parametrize('value', _CLASSES, ids=_name)
def test_base_class(value: type[BaseException]) -> None:
    '''Every exception MUST be a FRITException, and every warning a FRITWarning, except for those that do not report an error.'''
    if issubclass(value, CancelledError) or _name(value) in _CONTROL_FLOW:
        return

    assert issubclass(value, FRITWarning if issubclass(value, Warning) else FRITException)


def test_no_bare_base_classes() -> None:
    '''The base classes MUST NOT be raised or emitted directly.'''
    bases = ('FRITException', 'FRITWarning')
    found = []

    for name, tree in _SOURCES:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Raise) and _called(node.exc) in bases
                or isinstance(node, ast.Call) and _called(node) in bases
            ):
                found.append((name, node.lineno))
            elif isinstance(node, ast.Call) and _called(node) in ('warn', 'warn_explicit'):
                arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
                if any(_called(argument) == 'FRITWarning' for argument in arguments):
                    found.append((name, node.lineno))

    assert found == []


@pytest.mark.parametrize('value', [value for value in _CLASSES if not issubclass(value, Warning)], ids=_name)
def test_pickling(value: type[BaseException]) -> None:
    '''Every exception MUST be the same after crossing a process boundary.'''
    _check_pickling(value(*_ARGUMENTS.get(_name(value), ('message',))))


@pytest.mark.parametrize('error', (
    ConfigError('message', reason='reason'),
    ConfigKeyError('message', reason='reason'),
    CLIError('message', ExitStatus.BAD_ROM, logger_name='frit.test'),
), ids=lambda error: type(error).__name__)
def test_pickling_keyword_arguments(error: Exception) -> None:
    '''Attributes that can only be set with keyword arguments MUST be preserved.'''
    _check_pickling(error)


def _check_pickling(error: BaseException) -> None:
    error.add_note('note')
    restored = pickle.loads(pickle.dumps(error))
    value = type(error)
    assert type(restored) is value
    assert restored.args == error.args
    assert str(restored) == str(error)
    attributes = [name for base in value.__mro__ for name in vars(base).get('__slots__', ())]
    assert {name: getattr(restored, name) for name in attributes} == {name: getattr(error, name) for name in attributes}
    assert vars(restored) == vars(error)
    assert restored.__notes__ == ['note']
