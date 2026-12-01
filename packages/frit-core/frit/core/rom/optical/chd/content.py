# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Detection of the type of content stored in a CHD file.

   `CONTENT_TYPES` maps metadata tags to the view class used for CHDs that
   carry them, checked in order. Supporting a new kind of CHD only requires
   a view class accepting a CHDFile and a `name` keyword, and an entry here.
'''

from contextlib import ExitStack
from typing import TYPE_CHECKING
lazy from weakref import finalize

from .cd import CHDCD
from .dvd import CHDDVD
from .file import (
    METADATA_AV,
    METADATA_CD_LEGACY,
    METADATA_CD_TRACK_V1,
    METADATA_CD_TRACK_V2,
    METADATA_DVD,
    METADATA_GD_LEGACY,
    METADATA_GD_TRACK,
    METADATA_HARD_DISK,
    CHDFile,
    read_header,
)
from ....types.exceptions import FRITException
lazy from ....file import open_file
lazy from ....file.node import FileBase

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from .file import CHDHeader, CHDTuning
    from ....file import FileObjectInfo
    from ....types.file import ROBinary

CONTENT_TYPES: Final = (
    (frozenset((METADATA_CD_TRACK_V2, METADATA_CD_TRACK_V1, METADATA_CD_LEGACY, METADATA_GD_TRACK, METADATA_GD_LEGACY)), CHDCD),
    (frozenset((METADATA_DVD,)), CHDDVD),
)

# Kinds of CHD that are recognized but have no view yet.
UNSUPPORTED_CONTENT: Final = (
    (METADATA_HARD_DISK, 'hard disk'),
    (METADATA_AV, 'A/V'),
)


def open_chd(
    file: ROBinary, *, parent: CHDFile | None = None, name: str = 'CHD', tuning: CHDTuning | None = None,
) -> CHDCD | CHDDVD:
    '''Open a CHD and return the view matching its content.

       Supply an open CHDFile as `parent` for a child CHD. Use
       open_chd_file() to resolve parents from file paths.

       Pass `tuning` to override the CHDTuning for the opened reader.
       The caller retains ownership of `file`. Raises NotImplementedError for
       recognized but unsupported content and ValueError otherwise.'''
    return _content_view(CHDFile(file, parent=parent, tuning=tuning), name)


class CHDParentError(FRITException, ValueError):
    '''A CHD parent could not be resolved.'''


def open_chd_file(
    file: FileObjectInfo, *, parent_path: Path | None = None, tuning: CHDTuning | None = None,
) -> CHDCD | CHDDVD:
    '''Open a CHD from frit.core.file.open_file(), resolving its parents.

       Scan sibling files with a case-insensitive `.chd` extension in the
       same directory or archive directory for the parent digests in the
       header. If `parent_path` is given, use that file as the immediate
       parent and look for its ancestors among its own siblings. A missing
       or cyclic parent chain or an unreadable or mismatched explicit parent
       raises CHDParentError.

       Pass `tuning` to override the CHDTuning for the reader and its parent chain.
       The caller retains ownership of `file`. The returned view retains
       the streams opened for the parent chain for lazy reads. Keep `file`
       open while using the returned view.'''
    header = read_header(file.file)
    with ExitStack() as stack:
        chd = _load_chd(file, header, frozenset(), stack, parent_path=parent_path, tuning=tuning)
        view = _content_view(chd, file.path.name)
        if header.has_parent:
            owned = stack.pop_all()
            try:
                finalize(chd, owned.close)
            except BaseException:
                owned.close()
                raise
        return view


def _load_chd(
    file: FileObjectInfo,
    header: CHDHeader,
    ancestors: frozenset[Path],
    owned: ExitStack,
    *,
    parent_path: Path | None = None,
    tuning: CHDTuning | None = None,
) -> CHDFile:
    if not header.has_parent:
        return CHDFile(file.file, tuning=tuning)

    ancestors = ancestors | {file.path}
    skip = file.node.skip_container_formats
    if parent_path is not None:
        with ExitStack() as stack:
            try:
                parent = stack.enter_context(open_file(parent_path, skip_container_formats=skip))
                parent_header = read_header(parent.file)
            except (FRITException, NotImplementedError, OSError, ValueError) as exc:
                raise CHDParentError(f'Cannot open CHD parent {parent_path} for {file.path}') from exc
            if not header.matches_parent(parent_header):
                raise CHDParentError(f'CHD parent {parent_path} does not match {file.path}')
            if parent.path in ancestors:
                raise CHDParentError(f'CHD parent chain is cyclic at {parent.path}')
            chd = CHDFile(file.file, parent=_load_chd(parent, parent_header, ancestors, stack, tuning=tuning), tuning=tuning)
            owned.enter_context(stack.pop_all())
            return chd

    digests = ', '.join(digest.hex() for digest in (header.parent_sha1, header.parent_md5) if digest is not None)
    if not digests:
        raise CHDParentError(f'CHD {file.path} requires a parent and has no parent digest')

    chain_error = None
    for node in sorted(file.node.parent.children):
        if not isinstance(node, FileBase) or node.path == file.path or not node.file_name.lower().endswith('.chd'):
            continue
        with ExitStack() as stack:
            try:
                parent = stack.enter_context(open_file(node.path, skip_container_formats=skip))
                parent_header = read_header(parent.file)
            except (FRITException, NotImplementedError, OSError, ValueError):
                continue
            if not header.matches_parent(parent_header):
                continue
            if parent.path in ancestors:
                chain_error = CHDParentError(f'CHD parent chain is cyclic at {parent.path}')
                continue
            try:
                parent_chd = _load_chd(parent, parent_header, ancestors, stack, tuning=tuning)
            except CHDParentError as exc:
                chain_error = exc
                continue
            chd = CHDFile(file.file, parent=parent_chd, tuning=tuning)
            owned.enter_context(stack.pop_all())
            return chd

    if chain_error is not None:
        raise chain_error
    raise CHDParentError(f'CHD {file.path} requires a parent ({digests}). No matching sibling CHD was found.')


def _content_view(chd: CHDFile, name: str) -> CHDCD | CHDDVD:
    tags = {entry.tag for entry in chd.metadata}
    for content_tags, view in CONTENT_TYPES:
        if tags & content_tags:
            return view(chd, name=name)
    for tag, description in UNSUPPORTED_CONTENT:
        if tag in tags:
            raise NotImplementedError(f'Unsupported CHD content: {description}')
    raise ValueError('Unrecognized CHD content')
