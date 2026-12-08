# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Submission and output handling shared by the MCP tools.

   ToolInputs resolves the files a tool is given, either as server-local
   paths or as Base64 submissions cached for the duration of the call.
   ToolOutputs stages the files a tool writes, publishes them to a
   server-local output path or returns them as Base64 data, and builds
   the results reporting them. Both read the current configuration
   snapshot of the tool state on every call.'''

import contextlib

from typing import TYPE_CHECKING, Any
lazy import base64
lazy import os
lazy import stat

lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
lazy from frit.core.util import open_shared, publish_new_output, read_shared_bytes
lazy from frit.frontend._common.container import UnsupportedContainerError, container_tree
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from . import _worker

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Self

    from frit.core.file.patch import Patch
    from frit.core.types.format import AutodetectionRegistry, LiteAutodetectionRegistry
    from frit.frontend._common.container import Directory as ContainerDirectory

    from .tools import ToolState

#: A format registry whose excluded format IDs can be normalized.
type ExclusionRegistry = AutodetectionRegistry[Any, Any] | LiteAutodetectionRegistry[Any]


def excluded(registry: ExclusionRegistry, ids: list[str] | None, default: tuple[str, ...]) -> tuple[str, ...]:
    '''Return the format IDs to exclude, given by a tool call or else taken from the configuration, normalized by the registry.

    Normalizing loads the plugins providing formats for the registry, and logs a warning for and drops unknown IDs.
    '''
    return registry.normalize_excluded(default if ids is None else ids)


def output_set(output: Path) -> list[Path]:
    '''Return the regular files written to the directory of output by ToolOutputs.files(), with output itself last.'''
    companions = sorted(
        each for each in output.parent.iterdir() if each != output and stat.S_ISREG(each.lstat().st_mode)
    )
    return [*companions, output]


class ToolInputs:
    '''Resolve the input files of tool calls for a tool state.'''
    __slots__ = ('_state',)

    def __init__(self: Self, state: ToolState, /) -> None:
        self._state = state

    def local_path(self: Self, value: str) -> Path:
        '''Return the absolute server-local path `value`, if local files are enabled.'''
        if not self._state.snapshot.local_files:
            raise ToolError('Local file access is disabled by mcp.local-files')
        if not value.strip():
            raise ToolError('A local path must be nonempty')
        return Path(value).absolute()

    @contextlib.contextmanager
    def file(
        self: Self, data: str | None, filename: str | None, file_path: str | None, files: dict[str, str] | None = None,
        *, prefix: str = '',
    ) -> Generator[tuple[Path, str], None, None]:
        '''Open a server-local path or keep a Base64 submission cached for the duration of the call.

        `prefix` is prepended to the names of the arguments in error messages, such as `patch_` for `patch_data`, whose
        path argument is then named `patch_path`, or `patches[0].` for the fields of a list element.

        files maps the filenames of a set of files submitted together to their Base64 data, with filename naming the
        primary file of the set, which is the one provided.
        '''
        path_arg = f'{prefix}path' if prefix.endswith('_') else f'{prefix}file_path'
        if files is not None:
            if data is not None or file_path is not None:
                raise ToolError(f'files cannot be given together with {prefix}data or {path_arg}')
            if filename is None:
                raise ToolError(f'Specify {prefix}filename to name the primary file of files')

            with self._state.submissions.files(filename, files) as stored:
                yield stored, filename

            return

        if file_path is None:
            if data is None or filename is None:
                raise ToolError(f'Specify both {prefix}data and {prefix}filename, or specify {path_arg}')

            with self._state.submissions.file(data, filename) as stored:
                yield stored, filename

            return

        if not self._state.snapshot.local_files:
            raise ToolError('Local file submissions are disabled by mcp.local-files')
        if data is not None or filename is not None:
            raise ToolError(f'{path_arg} cannot be given together with {prefix}data or {prefix}filename')
        if not file_path.strip():
            raise ToolError(f'{path_arg} must be nonempty')

        try:
            local = self.local_path(file_path)
            mode = local.stat().st_mode
        except (OSError, ValueError) as e:
            raise ToolError(f'Cannot access local file {file_path}: {e}') from e

        if not stat.S_ISREG(mode):
            raise ToolError(f'Local path {file_path} must identify a regular file')

        yield local, local.name

    @contextlib.contextmanager
    def source(
        self: Self, data: str | None, filename: str | None, file_path: str | None, files: dict[str, str] | None = None,
        *, prefix: str = '',
    ) -> Generator[tuple[Path, str], None, None]:
        '''Like file(), but a server-local directory given as file_path is yielded as it is.'''
        if file_path is not None and data is None and filename is None and files is None and self._state.snapshot.local_files:
            path = self.local_path(file_path)
            if path.is_dir():
                yield path, path.name
                return
        with self.file(data, filename, file_path, files, prefix=prefix) as source:
            yield source

    def patch_exclusions(self: Self, exclusions: list[str] | None) -> tuple[str, ...]:
        '''Return the patch formats to exclude, given by a tool call or else configured.'''
        return excluded(PATCH_REGISTRY, exclusions, self._state.snapshot.default_exclude_patch)

    def container_exclusions(self: Self, exclusions: list[str] | None) -> tuple[str, ...]:
        '''Return the container formats to exclude, given by a tool call or else configured.'''
        return excluded(CONTAINER_REGISTRY, exclusions, self._state.snapshot.default_exclude_container)

    @contextlib.contextmanager
    def patch(
        self: Self, data: str | None, filename: str | None, file_path: str | None, format: str | None, exclusions: list[str] | None,
        *, prefix: str = 'patch_',
    ) -> Generator[Patch, None, None]:
        '''Load a submitted patch, closing it when the call ends. `prefix` is used as for file().'''
        with self.file(data, filename, file_path, prefix=prefix) as (path, name):
            patch = _worker._load_patch(path, name, format, self.patch_exclusions(exclusions), self._state.snapshot.patch_limits)
            with contextlib.closing(patch):
                yield patch

    @contextlib.contextmanager
    def container(
        self: Self, data: str | None, filename: str | None, file_path: str | None, format: str | None,
        exclude_container_formats: list[str] | None,
    ) -> Generator[ContainerDirectory, None, None]:
        '''Load a submitted container and yield its root directory.'''
        with self.file(data, filename, file_path) as (source, name):
            container = _worker._load_container(source, name, format, self.container_exclusions(exclude_container_formats))
            try:
                root = container_tree(container)
            except UnsupportedContainerError as error:
                raise ToolError(str(error)) from error
            yield root


class ToolOutputs:
    '''Stage, publish and report the output files of tool calls for a tool state.'''
    __slots__ = ('_inputs', '_state')

    def __init__(self: Self, state: ToolState, inputs: ToolInputs, /) -> None:
        self._state = state
        self._inputs = inputs

    @contextlib.contextmanager
    def file(self: Self, output_path: str | None, filename: str = 'output') -> Generator[Path, None, None]:
        '''Yield a path in a new temporary directory to write one output file to, and publish it to output_path.

        Without output_path, the file named `filename` is left for the tool to return, and is removed after the call.
        '''
        destination = None if output_path is None else self._inputs.local_path(output_path)
        if destination is not None and os.path.lexists(destination):
            raise FileExistsError(f'Output already exists: {destination}')
        parent = None if destination is None else destination.parent
        with TemporaryDirectory(prefix='.frit-', dir=parent) as directory:
            output = Path(directory) / (filename if destination is None else destination.name)
            yield output
            if destination is not None:
                publish_new_output(output, destination)

    @contextlib.contextmanager
    def files(self: Self, output_path: str | None, filename: str = 'output') -> Generator[Path, None, None]:
        '''Like file(), but for outputs made of several files written next to the yielded path.

        The files are named after the yielded path, which is the primary file, as converters name them. Every file is
        published, the primary file last, so that its appearance means the set is complete. If any of them exists
        already, or publishing fails, nothing is left at the destination.
        '''
        destination = None if output_path is None else self._inputs.local_path(output_path)
        if destination is not None and os.path.lexists(destination):
            raise FileExistsError(f'Output already exists: {destination}')
        parent = None if destination is None else destination.parent
        with TemporaryDirectory(prefix='.frit-', dir=parent) as directory:
            output = Path(directory) / (filename if destination is None else destination.name)
            yield output
            if destination is not None:
                files = output_set(output)
                targets = [destination.parent / each.name for each in files]
                for target in targets:
                    if os.path.lexists(target):
                        raise FileExistsError(f'Output already exists: {target}')
                published: list[Path] = []
                try:
                    for each, target in zip(files, targets, strict=True):
                        publish_new_output(each, target)
                        published.append(target)
                except BaseException:
                    for target in published:
                        target.unlink(missing_ok=True)
                    raise

    def file_result(self: Self, output: Path, output_path: str | None) -> dict[str, Any]:
        '''Report one output file as its published path and size, or as Base64 data within mcp.max-cat-size.'''
        if output_path is not None:
            return {'result': {'path': output_path, 'size': output.stat().st_size}}
        with open_shared(output) as stream:
            limit = self._state.snapshot.max_cat_size
            data = stream.read() if limit is None else stream.read(limit + 1)
        return self.binary_result(data)

    def files_result(self: Self, output: Path, output_path: str | None) -> dict[str, Any]:
        '''Report an output written by files() as file_result() does, listing every file when there are several.

        With no output_path, several files are returned as a mapping of filenames to Base64 data, together with the
        name of the primary file, and mcp.max-cat-size limits their total size.
        '''
        files = output_set(output)
        if len(files) == 1:
            return self.file_result(output, output_path)
        if output_path is not None:
            parent = Path(output_path).parent
            result = self.file_result(output, output_path)
            result['result']['files'] = [{'path': str(parent / each.name), 'size': each.stat().st_size} for each in files]
            return result
        if (limit := self._state.snapshot.max_cat_size) is not None and sum(each.stat().st_size for each in files) > limit:
            raise ToolError('Binary output exceeds mcp.max-cat-size')
        return {'result': {
            'primary': output.name,
            'files': {each.name: base64.b64encode(read_shared_bytes(each)).decode('ascii') for each in files},
        }}

    def binary_result(self: Self, data: bytes) -> dict[str, Any]:
        '''Return `data` as Base64, within mcp.max-cat-size.'''
        if (limit := self._state.snapshot.max_cat_size) is not None and len(data) > limit:
            raise ToolError('Binary output exceeds mcp.max-cat-size')
        return {'result': base64.b64encode(data).decode('ascii')}


__all__ = ('ExclusionRegistry', 'ToolInputs', 'ToolOutputs', 'excluded', 'output_set')
