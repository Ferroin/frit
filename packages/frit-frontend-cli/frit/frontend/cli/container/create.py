# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container creation and conversion commands for frit.'''

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy from tempfile import TemporaryDirectory

import click

lazy from frit.core.file.container import REGISTRY
lazy from frit.core.file.node import Archive, Container, WritableContainer, observe_creation

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS, get_container
lazy from ..util import copy_progress, processing_status, publish_new_output

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager
    from typing import Final

    from frit.core.file.node import CreateFlagValue

_CREATION_FLAGS: Final = click.option(
    '--flags', '--flag', 'flags', multiple=True, metavar='NAME[=VALUE]',
    help='Set a format-specific creation flag. May be given multiple times. '
         'Run `frit container format info FORMAT` to list supported flags.',
)


def _creation_options(fmt: str, values: tuple[str, ...]) -> tuple[type[WritableContainer], frozendict[str, CreateFlagValue]]:
    '''Get the writable format and parse the flags it declares.'''
    cls = REGISTRY[fmt]
    if not issubclass(cls, WritableContainer):
        raise click.ClickException(f'{fmt} does not support container creation')

    declared = cls.META.create_flags
    flags: dict[str, CreateFlagValue] = {}

    for item in values:
        name, separator, raw = item.partition('=')
        if name not in declared:
            raise click.BadParameter(f'Unknown flag {name!r} for {fmt} containers', param_hint='--flags')
        if name in flags:
            raise click.BadParameter(f'Flag {name!r} given more than once', param_hint='--flags')

        flag = declared[name]
        try:
            if flag.type is bool:
                flags[name] = click.BOOL.convert(raw, None, None) if separator else True
            elif not separator:
                raise ValueError(f'Flag {name!r} requires a value')
            elif flag.type is int:
                flags[name] = int(raw, 0)
            else:
                flags[name] = raw
        except (ValueError, click.BadParameter) as error:
            raise click.BadParameter(f'Invalid value for flag {name!r}: {error}', param_hint='--flags') from error

    try:
        return cls, cls.check_flags(flags)
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint='--flags') from error


@contextmanager
def _creation_progress(total: Callable[[], int]) -> Generator[None, None, None]:
    '''Show the uncompressed bytes added to the container out of `total` on a terminal.'''
    with copy_progress('Generating Container', total) as progress:
        if progress is None:
            yield
        else:
            with observe_creation(progress):
                yield


def _input_size(path: Path) -> int:
    '''Return the size of a file, or the total size of the files under a directory.'''
    if path.is_dir():
        return sum(item.stat().st_size for item in path.rglob('*') if item.is_file())
    return path.stat().st_size


def _write_container(
    source: Path | Container,
    cls: type[WritableContainer],
    output: Path,
    flags: frozendict[str, CreateFlagValue],
) -> None:
    '''Write the container and publish it only after creation succeeds.

       For a path source, the uncompressed bytes added are shown on a
       terminal. Otherwise, only a status is shown.'''
    if output.exists() or output.is_symlink():
        raise click.ClickException(f'Output already exists: {output}')

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(source, Container):
            status: AbstractContextManager[object] = processing_status('Generating Container')
        else:
            path = source
            status = _creation_progress(lambda: _input_size(path))
        with status, TemporaryDirectory(prefix='.frit-', dir=output.parent) as directory:
            temporary = Path(directory) / output.name
            try:
                if isinstance(source, Container):
                    source.convert(cls, temporary, flags)
                else:
                    cls.create(source, temporary, flags)
            # Container backends may raise library-specific errors while reading or writing data.
            except Exception as error:
                raise click.ClickException(f'Could not write {output}: {error}') from error
            publish_new_output(str(temporary), output)
    except OSError as error:
        raise click.ClickException(f'Could not write {output}: {error}') from error


@click.command()
@_CREATION_FLAGS
@click.argument('fmt', metavar='FORMAT', type=CONTAINER_ID_TYPE)
@click.argument('INPUT', type=click.Path(exists=True, readable=True, path_type=Path))
@click.argument('OUTPUT', type=click.Path(path_type=Path))
def create(fmt: str, input: Path, output: Path, flags: tuple[str, ...] = ()) -> None:
    '''Create a container from an input file or directory.

       A directory input requires an archive format. If OUTPUT is an existing
       directory, write INPUT's name with the output format extension appended.

       For a list of supported container formats, run `frit container format list`.'''
    cls, options = _creation_options(fmt, flags)

    if input.is_dir() and not issubclass(cls, Archive):
        raise click.ClickException('A directory input requires an archive output format')

    if output.is_dir():
        extensions = REGISTRY[fmt].META.file_extensions
        suffix = min(extensions, key=lambda extension: (len(extension), extension), default='')
        name = input.name or input.resolve().name
        output = output / f'{name}{suffix}'

    _write_container(input, cls, output, options)


@click.command()
@_CREATION_FLAGS
@click.option(
    '--input-format', '--source-format', 'ifmt', type=CONTAINER_ID_TYPE, metavar='INPUTFORMAT',
    help='Assume the source container is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_CONTAINER_FORMATS
@click.argument('INPUTFILE', type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path))
@click.argument('OUTPUTFORMAT', metavar='OUTPUTFORMAT', type=CONTAINER_ID_TYPE)
@click.argument('OUTPUTFILE', type=click.Path(dir_okay=False, path_type=Path))
@click.pass_context
def convert(
    ctx: click.Context,
    inputfile: Path,
    outputformat: str,
    outputfile: Path,
    ifmt: str | None = None,
    flags: tuple[str, ...] = (),
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Convert a container from one format to another.

       A compressed-file output requires a source containing exactly one file.

       For a list of supported container formats, run `frit container format list`.'''
    cls, options = _creation_options(outputformat, flags)
    source = get_container(ctx, inputfile, ifmt, exclude_container_formats)
    if isinstance(source, Archive) and not issubclass(cls, Archive) and len(source.file_members) != 1:
        raise click.ClickException('A source archive must contain exactly one file for conversion to a non-archive format')

    _write_container(source, cls, outputfile, options)
