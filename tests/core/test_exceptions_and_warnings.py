# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Checks that the exceptions and warnings of every package follow the conventions of FRITException and FRITWarning.'''

import ast

from importlib import import_module
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, Self
lazy import copy
lazy import pickle

lazy from concurrent.futures import ProcessPoolExecutor
lazy from json import JSONDecodeError
lazy from multiprocessing import get_context

import pytest

from frit.config.keys import ConfigKeyError
from frit.config.loader import ConfigError, load_config_file
from frit.core.dat.write import WriteReport
from frit.core.file.exceptions import ContainerError
from frit.core.types.exceptions import FRITException, InvalidPath, NotFirstVolume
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


# Exceptions that do not report an error, but that an operation was cancelled, or that only leave nested functions.
_CONTROL_FLOW: Final = frozenset({'frit.frontend._common.scan.RunCancelled', 'frit.frontend.cli.config.setup._Quit'})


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
    if _name(value) in _CONTROL_FLOW:
        # Code handling errors MUST NOT handle these.
        assert not issubclass(value, Exception)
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
            elif isinstance(node, ast.Call) and _called(node) in ('warn', 'warn_explicit', 'warn_with_cause'):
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


class _Unpicklable(Exception):
    '''An exception that can be pickled, but not unpickled, as its arguments are not those of __init__().'''

    def __init__(self: Self, first: str, second: str) -> None:
        super().__init__(first + second)


def _chain(error: BaseException, *causes: BaseException) -> BaseException:
    '''Return `error`, caused by the first of `causes`, which is caused by the second, and so on.'''
    for effect, cause in pairwise((error, *causes)):
        effect.__cause__ = cause

    return error


def _causes(error: BaseException | None) -> list[tuple[type[BaseException], str]]:
    '''Return the types and messages of the causes of an exception.'''
    causes = []

    while error is not None and (error := error.__cause__) is not None:
        causes.append((type(error), str(error)))

    return causes


@pytest.mark.parametrize('error', (
    InvalidPath('message'),
    NotFirstVolume('message', Path('first.rar')),
    ConfigError('message', reason='reason'),
    ContainerError(5, 'message', 'file.bin'),
), ids=lambda error: type(error).__name__)
def test_pickling_causes(error: Exception) -> None:
    '''The whole chain of causes MUST be preserved, whether they are exceptions of frit or not, with their attributes.'''
    inner = ConfigKeyError('inner', reason='why')
    _chain(error, ValueError('first'), inner, OSError(2, 'No such file', 'x.bin'))
    _check_pickling(error)
    restored = pickle.loads(pickle.dumps(error))
    expected = [(ValueError, 'first'), (ConfigKeyError, 'inner'), (FileNotFoundError, "[Errno 2] No such file: 'x.bin'")]
    assert _causes(restored) == _causes(copy.copy(error)) == expected
    assert restored.__context__ is restored.__cause__
    assert restored.__suppress_context__
    assert restored.__cause__.__cause__.reason == 'why'


def test_pickling_unpicklable_cause() -> None:
    '''Causes that cannot be pickled or unpickled MUST be left out without affecting the others.'''
    unpicklable = ValueError(lambda: None)
    error = _chain(InvalidPath('message'), unpicklable, _Unpicklable('a', 'b'), KeyError('last'))
    assert _causes(pickle.loads(pickle.dumps(error))) == [(KeyError, "'last'")]
    assert _causes(pickle.loads(pickle.dumps(_chain(InvalidPath('message'), ValueError(lambda: None))))) == []


def test_pickling_cause_not_loadable(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A cause whose type does not exist in the receiving process MUST be left out.'''
    data = pickle.dumps(_chain(InvalidPath('message'), _Local('a'), KeyError('last')))
    monkeypatch.delattr(f'{__name__}._Local')
    restored = pickle.loads(data)
    assert str(restored) == 'message'
    assert _causes(restored) == [(KeyError, "'last'")]


class _Local(Exception):
    '''An exception that is removed from this module by a test.'''


def test_pickling_cause_cycle() -> None:
    '''A cycle of causes MUST NOT prevent an exception from being pickled.'''
    first, second = InvalidPath('first'), InvalidPath('second')
    _chain(first, second, first)
    assert _causes(pickle.loads(pickle.dumps(first))) == [(InvalidPath, 'second')]


def test_cause_from_worker_process(tmp_path: Path) -> None:
    '''The cause of an exception raised in a worker process MUST be available as its context, as its cause is the remote traceback.'''
    path = tmp_path / 'config.json'
    path.write_text('{', encoding='utf-8')

    # The function has to be one of frit, as the worker process may not be able to import this module.
    with ProcessPoolExecutor(1, mp_context=get_context('spawn')) as pool:
        error = pool.submit(load_config_file, path).exception()

    assert isinstance(error, ConfigError)
    assert isinstance(error.__context__, JSONDecodeError)
    assert error.__context__.doc == '{'
    assert 'JSONDecodeError: ' in str(error.__cause__)
