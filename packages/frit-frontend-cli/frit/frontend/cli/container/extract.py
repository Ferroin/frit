# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container extraction commands for frit.'''

from pathlib import Path
from typing import TYPE_CHECKING

import click

lazy from frit.core.file.node import Archive, CompressedFile, clean_member_path

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS, get_container
lazy from ..util import new_output, processing_status

if TYPE_CHECKING:
    from collections.abc import Callable

    from frit.core.types.file import WRBinary


def _extract_file(output: Path, name: str, copy: Callable[[WRBinary], None]) -> None:
    '''Publish an extracted file at the requested path or inside an existing directory.'''
    if output.is_dir():
        if output.is_symlink() or output.is_junction():
            raise ValueError('Extraction directory must not be a link')
        output = output / name

    output.parent.mkdir(parents=True, exist_ok=True)
    with new_output(output) as stream:
        copy(stream)


@click.command()
@click.option(
    '--format', 'fmt', type=CONTAINER_ID_TYPE,
    help='Assume the container is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_CONTAINER_FORMATS
@click.argument('INPUT', type=click.Path(path_type=Path))
@click.argument('OUTPUT', type=click.Path(path_type=Path))
@click.pass_context
def extract(
    ctx: click.Context,
    input: Path,
    output: Path,
    fmt: str | None = None,
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Extract a container or a path within an archive.

       Use a path such as archive.zip/dir/file to extract an archive member.
       A whole archive or an archive directory is extracted recursively into OUTPUT.
       For a single file, OUTPUT is a file path or an existing directory.'''
    container_path = input
    if not input.is_file():
        container_path = next((parent for parent in input.parents if parent.is_file()), input)

    container = get_container(ctx, container_path, fmt, exclude_container_formats)

    try:
        with processing_status('Extracting Container'):
            if container_path == input:
                if isinstance(container, CompressedFile):
                    _extract_file(output, container.file_name, container.copy_to)
                else:
                    container.extract_all(output)
            elif isinstance(container, Archive):
                relative = input.relative_to(container_path)
                member = next((name for name in container.file_members if Path(name) == relative), None)
                if member is None:
                    container.extract_directory(relative, output)
                else:
                    _extract_file(output, Path(clean_member_path(member)).name, lambda stream: container.extract_member(member, stream))
            else:
                raise ValueError(f'{container_path} is not an archive')
    except click.ClickException:
        raise
    # Container backends may raise library-specific errors while extracting data.
    except Exception as error:
        raise click.ClickException(f'Could not extract {input}: {error}') from error
