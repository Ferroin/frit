# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container creation and conversion commands for frit.'''

from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy from pathlib import PurePosixPath
lazy from tempfile import TemporaryDirectory

import rich_click as click

lazy from frit.core.dat.write import portable_component
lazy from frit.core.file.container import REGISTRY
lazy from frit.core.file.node import Archive, Container, WritableContainer, observe_creation
lazy from frit.frontend._common.selection import strip_extension

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS, get_container
from ..util import progress_option
lazy from .fs import File
lazy from ..util import copy_progress, parse_flags, publish_new_output

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import Final

    from frit.core.file.node import CompressedFile, CreateFlagValue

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

    flags = parse_flags(cls.META.create_flags, values, f'{fmt} containers')

    try:
        return cls, cls.check_flags(flags)
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint='--flags') from error


@contextmanager
def _creation_progress(total: Callable[[], int]) -> Generator[None, None, None]:
    '''Show the uncompressed bytes added to the container out of `total` when show_progress() allows it.'''
    with copy_progress('Generating Container', total) as progress:
        if progress is None:
            yield
        else:
            with observe_creation(progress):
                yield


def _input_size(source: Path | Container) -> int:
    '''Return the uncompressed size of the data a container will be created from.

       This is the size of a file, the total size of the files under a
       directory, the total uncompressed size of an archive's files, or
       the uncompressed size of a compressed file. Uncompressed sizes
       that cannot be found by seeking are measured by decompressing.'''
    match source:
        case Archive():
            return sum(File(opener=partial(source.open_member, member)).size() for member in source.file_members)
        case Path():
            if source.is_dir():
                return sum(item.stat().st_size for item in source.rglob('*') if item.is_file())
            return source.stat().st_size
        case _:
            # Creation only accepts archives and compressed files as container sources.
            return File(opener=partial(cast('CompressedFile', source).open, 'r')).size()


def _write_container(
    source: Path | Container,
    cls: type[WritableContainer],
    output: Path,
    flags: frozendict[str, CreateFlagValue],
) -> None:
    '''Write the container and publish it only after creation succeeds.

       The uncompressed bytes added are shown on a terminal.'''
    if output.exists() or output.is_symlink():
        raise click.ClickException(f'Output already exists: {output}')

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with _creation_progress(lambda: _input_size(source)), TemporaryDirectory(prefix='.frit-', dir=output.parent) as directory:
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


def _converted_name(source: Container, cls: type[WritableContainer]) -> str:
    '''Return the name of a container converted to the format `cls`, without the extension of that format.'''
    if not isinstance(source, Archive):
        return source.file_name
    if not issubclass(cls, Archive):
        # The name of a compressed file without its extension is that of the file in it. Names in archives can hold anything, such as
        # backslashes, which separate folders on Windows.
        return portable_component(PurePosixPath(source.file_members[0]).name) or 'output'

    return strip_extension(source.name, source.META.file_extensions)


@click.command()
@progress_option()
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
        suffix = REGISTRY.output_extension(REGISTRY[fmt])
        name = input.name or input.resolve().name
        output = output / f'{name}{suffix}'

    _write_container(input, cls, output, options)


@click.command()
@progress_option()
@_CREATION_FLAGS
@click.option(
    '--input-format', '--source-format', 'ifmt', type=CONTAINER_ID_TYPE, metavar='INPUTFORMAT',
    help='Assume the source container is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_CONTAINER_FORMATS
@click.argument('INPUTFILE', type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path))
@click.argument('OUTPUTFORMAT', metavar='OUTPUTFORMAT', type=CONTAINER_ID_TYPE)
@click.argument('OUTPUTFILE', type=click.Path(path_type=Path))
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
       If OUTPUTFILE is an existing directory, the container is written inside
       it with the preferred extension of the output format. It is named after
       the source without its extension, or after the file it contains if an
       archive is converted to a compressed file.

       For a list of supported container formats, run `frit container format list`.'''
    cls, options = _creation_options(outputformat, flags)
    source = get_container(ctx, inputfile, ifmt, exclude_container_formats)
    if isinstance(source, Archive) and not issubclass(cls, Archive) and len(source.file_members) != 1:
        raise click.ClickException('A source archive must contain exactly one file for conversion to a non-archive format')

    if outputfile.is_dir():
        outputfile /= _converted_name(source, cls) + REGISTRY.output_extension(REGISTRY[outputformat])

    _write_container(source, cls, outputfile, options)
