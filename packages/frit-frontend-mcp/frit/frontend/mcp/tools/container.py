# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools inspecting, creating, converting and browsing containers.'''

from typing import TYPE_CHECKING, Any
lazy from dataclasses import replace

lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.frontend._common.container import resolve_entry
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .. import _worker
lazy from .._io import excluded

if TYPE_CHECKING:

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the container tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_file = context.inputs.file
    submitted_source = context.inputs.source
    container_exclusions = context.inputs.container_exclusions
    open_container = context.inputs.container
    output_file = context.outputs.file
    file_result = context.outputs.file_result
    binary_result = context.outputs.binary_result
    container_writer = context.container_writer
    copy_destination = context.copy_destination
    copy_tree = context.copy_tree

    def container_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported container formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(CONTAINER_REGISTRY.keys())
        if aliases:
            formats |= set(CONTAINER_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def container_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified container format ID.'''
        format_id = _worker.format_id(CONTAINER_REGISTRY, format_id)
        if format_id not in CONTAINER_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized container format ID')
        fmt = CONTAINER_REGISTRY[format_id]
        return {'result': replace(fmt.META, preferred_extension=CONTAINER_REGISTRY.preferred_extension(fmt)).serializable_info}

    def container_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Run container format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_container = excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            kwargs = {'skip_formats': skip_container, 'return_all': include_all, 'ignore_extensions': ignore_extensions}
            return _worker.detect(state.roms, 'container', path, name, tuple(formats or ()), kwargs)

    def container_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a container from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_container = excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            return _worker.container_info(state.roms, path, name, format, skip_container)

    def container_verify(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Verify container structure, payload integrity, and stored checksums.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Each check reports passed as true, false, or null when it cannot be performed.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_container = excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            return _worker.container_verify(state.roms, path, name, format, skip_container)

    def container_create(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        flags: dict[str, str | int | bool] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Create a container from a Base64 file submission or a local file or directory.

        Provide filename with data. Return Base64 or write to a new local output_path.
        flags maps creation option names to values.
        '''
        cls = container_writer(output_format, flags)
        with submitted_source(data, filename, file_path) as (source, _), output_file(output_path) as output:
            cls.create(source, output, flags or {})
            return file_result(output, output_path)

    def container_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        format: str | None = None, exclude_container_formats: list[str] | None = None,
        flags: dict[str, str | int | bool] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Convert a container submitted by local path or Base64 data and filename. Return Base64 or write output_path.

        format selects the input container format directly instead of detecting it, and exclude_container_formats
        excludes formats from detection (by default those excluded in the configuration). flags sets format-specific
        options of the output format writer.
        '''
        cls = container_writer(output_format, flags)
        with submitted_file(data, filename, file_path) as (source, name), output_file(output_path) as output:
            container = _worker._load_container(source, name, format, container_exclusions(exclude_container_formats))
            container.convert(cls, output, flags or {})
            return file_result(output, output_path)

    def container_ls(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str = '/', format: str | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''List entries at a POSIX path inside a container, submitted by local path or Base64 data and filename.'''
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            name, entry = resolve_entry(root, path)
            entries = sorted(entry.items()) if isinstance(entry, dict) else [(name, entry)]
            return {'result': [{'name': key, 'type': 'directory' if isinstance(value, dict) else 'file'} for key, value in entries]}

    def container_stat(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str = '/', format: str | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Report the type and uncompressed size of an entry in a locally submitted or Base64-encoded container.'''
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            name, entry = resolve_entry(root, path)
            return {'result': {'name': name, 'type': 'directory' if isinstance(entry, dict) else 'file',
                               'size': None if isinstance(entry, dict) else entry.size()}}

    def container_cat(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str, format: str | None = None, exclude_container_formats: list[str] | None = None,
        offset: int = 0, length: int | None = None,
    ) -> dict[str, Any]:
        '''Read a file inside a container as Base64. Submit a local path or Base64 data and filename.

        offset and length select a byte range. Binary output is capped by mcp.max-cat-size.
        '''
        if offset < 0 or (length is not None and length < 0):
            raise ToolError('offset and length must be nonnegative')
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            _, entry = resolve_entry(root, path)
            if isinstance(entry, dict):
                raise IsADirectoryError(path)
            limit = state.snapshot.max_cat_size
            count = length
            if limit is not None:
                if entry.recorded_size is not None and (size := entry.recorded_size()) is not None:
                    available = max(size - offset, 0)
                    _worker.check_cat_size(available if length is None else min(available, length), limit)
                count = limit + 1 if length is None else min(length, limit + 1)
            if count == 0:
                return binary_result(b'')
            with entry.opener() as stream:
                remaining = offset
                while remaining and (chunk := stream.read(min(remaining, 1024 * 1024))):
                    remaining -= len(chunk)
                payload = stream.read() if count is None else stream.read(count)
            if limit is not None:
                _worker.check_cat_size(len(payload), limit)
            return binary_result(payload)

    def container_cp(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str, destination: str, format: str | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Copy a container file or directory tree to a server-local destination. Requires local file access.

        Submit the container by local path or Base64 data and filename. Existing files are never overwritten.
        '''
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            name, entry = resolve_entry(root, path)
            target = copy_destination(destination, name)
            copy_tree(target, entry)
            return {'result': {'path': str(target)}}

    return {
        'container_format_list': container_format_list,
        'container_format_info': container_format_info,
        'container_format_detect': container_format_detect,
        'container_info': container_info,
        'container_verify': container_verify,
        'container_create': container_create,
        'container_convert': container_convert,
        'container_ls': container_ls,
        'container_stat': container_stat,
        'container_cat': container_cat,
        'container_cp': container_cp,
    }


__all__ = ('tools',)
