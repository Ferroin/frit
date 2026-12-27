# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch support code for frit.core.file.

   This package is also the plugin module providing the built-in patch
   formats, with one plugin for each patch format module, named after that
   module. The modules are only imported when their plugin is loaded, which
   happens when `REGISTRY` is first read.'''

import logging

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING
lazy import os

lazy from pathlib import Path

from .base import (
    DEFAULT_LIMITS,
    CreatablePatch,
    GenerateFlag,
    GenerateProgress,
    Patch,
    PatchFormat,
    PatchLimits,
    generation_observer,
    observe_generation,
    report_generated,
)
from ...plugin import PluginKind, format_plugin
from ...version import VERSION
lazy from . import aps, bps, bsdiff, ips, pmsr, ppf, rup, ups, vcdiff, xdelta1
lazy from .exceptions import ApplyFailed, InvalidPatch, InvalidSource, PatchError, UnreadablePatch
lazy from ..node import Archive, ArchiveMemberBase, CompressedFile, DirectoryBase, Node, get_node
lazy from ...registry import PATCH_REGISTRY as REGISTRY
lazy from ...types.format import CompoundFormat, FormatMatch, InvalidFormat
lazy from ...util import record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator
    from contextlib import AbstractContextManager
    from typing import Final, Literal

    from .base import _PatchMeta
    from .. import FileObjectInfo
    from ...types.file import ROBinaryFile, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

type PatchStage = Literal['checking', 'patching']
type PatchProgress = Callable[[PatchStage], AbstractContextManager[None]]

_PATCH_PROGRESS: Final[ContextVar[PatchProgress | None]] = ContextVar('frit_patch_progress', default=None)


@contextmanager
def observe_patching(progress: PatchProgress) -> Iterator[None]:
    '''Observe patch stages within the current context.'''
    token = _PATCH_PROGRESS.set(progress)
    try:
        yield
    finally:
        _PATCH_PROGRESS.reset(token)


@contextmanager
def patch_stage(stage: PatchStage) -> Iterator[None]:
    '''Notify the current observer for the duration of a patch stage.'''
    progress = _PATCH_PROGRESS.get()
    if progress is None:
        yield
    else:
        with progress(stage):
            yield

#: The patch format modules, in the order their plugins are loaded.
_MODULES: Final = ('aps', 'bps', 'bsdiff', 'ips', 'pmsr', 'ppf', 'rup', 'ups', 'vcdiff', 'xdelta1')

FRIT_PLUGIN_API_MIN_VERSION: Final = (1, 0)
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in patch formats'
FRIT_PLUGIN_VERSION: Final = VERSION
FRIT_PLUGINS: Final = frozendict({
    module: format_plugin(
        module,
        module=__name__,
        name=f'Built-in {module} patch formats',
        kind=PluginKind.PATCH,
        registry=lambda: REGISTRY,
        modules=(f'{__name__}.{module}',),
    )
    for module in _MODULES
})


# Softpatch extensions in the order they are tried for each slot, with the ID of the patch format they imply. The first
# four mirror RetroArch (tasks/task_patch.c); frit's other formats follow. Formats that are not registered, such as those
# provided by disabled plugins, are skipped.
_AUTOPATCH_FORMATS: Final = (
    ('.ips', 'ips'),
    ('.bps', 'bps'),
    ('.ups', 'ups'),
    ('.xdelta', 'vcdiff'),
    ('.xdelta3', 'vcdiff'),
    ('.vcd', 'vcdiff'),
    ('.vcdiff', 'vcdiff'),
    ('.bsdiff', 'bsdiff'),
    ('.bdf', 'bsdiff'),
    ('.rup', 'rup'),
    ('.ppf', 'ppf'),
    ('.xdelta', 'xdelta1'),
)

# The unnumbered slot, followed by numbered slots 1 to 9, as in RetroArch.
_AUTOPATCH_SLOTS: Final = 10


def _strip_extension(name: str) -> str:
    '''Remove the last extension, keeping names whose only dot is the first character.'''
    dot = name.rfind('.')
    return name[:dot] if dot > 0 else name


def _autopatch_base(node: Node) -> Path | None:
    '''Return the path that softpatch names are built from, or None if there is no content.

       Archive members use the member name next to the archive, and
       compressed files use the name of the uncompressed file. Archives
       as a whole and directories have no content of their own. The path
       of a directory may also lack a name, as `.` does.'''
    match node:
        case Archive() | DirectoryBase():
            return None
        case ArchiveMemberBase():
            directory, name = node.archive.path.parent, node.path.name
        case CompressedFile():
            directory, name = node.path.parent, node.path.stem
        case _:
            directory, name = node.path.parent, node.path.name

    # The leading `.` component keeps Windows from taking the start of a member name for a drive letter.
    return directory / f'./{_strip_extension(name)}'


type _RegisteredPatchFormat = type[PatchFormat] | CompoundFormat[PatchFormat, _PatchMeta]


def _is_skipped(patch_type: _RegisteredPatchFormat, skip_formats: Collection[str]) -> bool:
    '''Check if a patch type is excluded by its ID or one of its aliases being listed in `skip_formats`.'''
    return patch_type.META.id in skip_formats or not patch_type.META.aliases.isdisjoint(skip_formats)


def _is_usable(patch_type: _RegisteredPatchFormat, skip_formats: Collection[str]) -> bool:
    '''Check if a patch type can be read and is not excluded, which for a compound format needs a member that this applies to.'''
    if not patch_type.META.read or _is_skipped(patch_type, skip_formats):
        return False

    return not isinstance(patch_type, CompoundFormat) or any(_is_usable(member, skip_formats) for member in patch_type.formats)


def patch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]:
    '''Return the lowercase extensions of all registered patch formats that can be read.

       Formats whose ID or an alias is listed in `skip_formats` are left
       out, as are the members of compound formats listed there. An
       extension that several formats share is only left out if none of them
       remain. The numbered extensions of softpatches, such as `.ips1`, are
       not included; see autopatch_extensions().'''
    skipped = {*skip_formats, *(
        member.META.id for patch_type in REGISTRY.values() if isinstance(patch_type, CompoundFormat) and _is_skipped(patch_type, skip_formats)
        for member in patch_type.formats
    )}
    return frozenset(
        extension.lower() for patch_type in REGISTRY.values()
        for member in (patch_type.formats if isinstance(patch_type, CompoundFormat) else (patch_type,)) if _is_usable(member, skipped)
        for extension in member.META.file_extensions
    )


def autopatch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]:
    '''Return every lowercase extension that autopatch_candidates() looks for, including the numbered ones, such as `.ips1`.

       Formats whose ID or an alias is listed in `skip_formats` are left
       out, as are compound formats if none of their members remain.'''
    return frozenset(
        f'{extension}{slot or ""}' for extension, fmt in _AUTOPATCH_FORMATS
        if (patch_type := REGISTRY.get(fmt)) is not None and _is_usable(patch_type, skip_formats)
        for slot in range(_AUTOPATCH_SLOTS)
    )


def _is_same_file(candidate: Path, node: Node) -> bool:
    '''Check if a softpatch candidate is the file of the node itself, such as a patch file named after its own slot.'''
    try:
        return os.path.samefile(candidate, node.path)
    except OSError:
        return False


def _is_candidate_file(path: Path) -> bool:
    '''Whether a softpatch candidate exists, recording the dependency on it for frit.core.util.track_path_dependencies().'''
    record_path_dependency(path)
    return path.is_file()


def _is_candidate_skipped(path: Path, patch_type: _RegisteredPatchFormat, skip_formats: Collection[str]) -> bool:
    '''Check whether an excluded compound member matches the candidate.'''
    if not isinstance(patch_type, CompoundFormat):
        return False

    try:
        return any(
            _is_skipped(member, skip_formats) and member.file_match(path) > FormatMatch.NO_MATCH
            for member in patch_type.formats
        )
    except OSError:
        # Application handles candidates that cannot be opened.
        return False


type AutopatchCandidates = tuple[tuple[tuple[Path, _RegisteredPatchFormat], ...], ...]


def autopatch_candidates(
    path: Path | Node,
    skip_formats: Collection[str] = (),
    *,
    skip_container_formats: Collection[str] = (),
) -> AutopatchCandidates:
    '''Return existing softpatch files for each slot, in lookup order.

       Slot 0 uses `<base><extension>`, and slots 1 to 9 append the slot
       number, such as `<base>.ips1`. Each slot lists the existing files in
       extension precedence order with the patch type their extension
       implies. The result ends at the first slot without any existing file.

       Files whose implied patch type has its ID or an alias listed in
       `skip_formats`, or can only be detected and not read, are treated
       as if they did not exist, as is the
       file of `path` itself, so that a patch file is never a softpatch
       for itself.

       When `path` is a Path, its node is looked up with the container
       formats listed in `skip_container_formats` excluded, as described
       for frit.core.file.node.get_node(). A Node is used as is.'''
    node = get_node(path, skip_container_formats=skip_container_formats) if isinstance(path, Path) else path
    base = _autopatch_base(node)

    if base is None:
        return ()

    _LOGGER.info(f'Collecting autodetected patches for softpatching of {node.path}')
    patch_types = tuple(
        (extension, patch_type) for extension, fmt in _AUTOPATCH_FORMATS
        if (patch_type := REGISTRY.get(fmt)) is not None and patch_type.META.read and not _is_skipped(patch_type, skip_formats)
    )
    ret = []

    for slot in range(_AUTOPATCH_SLOTS):
        suffix = str(slot) if slot else ''
        candidates = tuple(filter(
            lambda x: (
                _is_candidate_file(x[0]) and not _is_same_file(x[0], node) and not _is_candidate_skipped(x[0], x[1], skip_formats)
            ),
            ((base.with_name(f'{base.name}{extension}{suffix}'), patch_type) for extension, patch_type in patch_types),
        ))

        if not candidates:
            break

        ret.append(candidates)

    return tuple(ret)


def autopatch_names(path: Path | Node, *, skip_container_formats: Collection[str] = ()) -> frozenset[Path]:
    '''Return every path that a softpatch file for `path` could have, whether or not it exists.

       This is for telling the files that are only looked at to find
       softpatches from others that the data of a file depends on.
       `skip_container_formats` is used as for autopatch_candidates().'''
    node = get_node(path, skip_container_formats=skip_container_formats) if isinstance(path, Path) else path
    base = _autopatch_base(node)

    if base is None:
        return frozenset()

    return frozenset(
        base.with_name(f'{base.name}{extension}{slot or ""}') for extension, _ in _AUTOPATCH_FORMATS for slot in range(_AUTOPATCH_SLOTS)
    )


def get_autopatches(
    path: Path | Node,
    skip_formats: Collection[str] = (),
    *,
    skip_container_formats: Collection[str] = (),
) -> tuple[Path, ...]:
    '''Get the preferred softpatch file for each slot, in application order.

       A preferred file that fails to load or apply is skipped in favor of
       the next file in its slot by apply_autopatches(). Files and
       container formats are excluded based on `skip_formats` and
       `skip_container_formats` as for autopatch_candidates().'''
    return tuple(slot[0][0] for slot in autopatch_candidates(path, skip_formats, skip_container_formats=skip_container_formats))


def apply_autopatches(
    path: Path | Node,
    source: ROBinaryFile,
    new_target: Callable[[], RWBinaryFile],
    skip_formats: Collection[str] = (),
    *,
    skip_container_formats: Collection[str] = (),
    limits: PatchLimits = DEFAULT_LIMITS,
    candidates: AutopatchCandidates | None = None,
) -> tuple[tuple[Patch, ...], ROBinaryFile]:
    '''Apply automatically detected softpatches to a source stream.

       For each slot, the first file that loads and applies successfully
       is used, and application stops at the first slot where no file
       applies. Each patch applies to the output of the previous one,
       written to a stream created by `new_target`. Returns the applied
       patches and the final stream, which is `source` if none applied.
       Files and container formats are excluded based on `skip_formats`
       and `skip_container_formats` as for autopatch_candidates().
       Patches are loaded with the given `limits`. If `candidates` is
       supplied, use the groups already returned by autopatch_candidates()
       and skip discovery. The skip options only apply to discovery.'''
    if candidates is None:
        with patch_stage('checking'):
            candidates = autopatch_candidates(path, skip_formats, skip_container_formats=skip_container_formats)

    if not candidates:
        return (), source

    with patch_stage('patching'):
        return _apply_autopatch_candidates(path, candidates, source, new_target, limits)


def _apply_autopatch_candidates(
    path: Path | Node,
    candidates: AutopatchCandidates,
    source: ROBinaryFile,
    new_target: Callable[[], RWBinaryFile],
    limits: PatchLimits,
) -> tuple[tuple[Patch, ...], ROBinaryFile]:
    '''Apply the first suitable patch in each slot.'''
    applied: list[Patch] = []
    current: ROBinaryFile = source

    for slot in candidates:
        for candidate, patch_type in slot:
            target = new_target()

            try:
                loaded = load_patch(candidate, patch_type, limits=limits)
            except (PatchError, OSError, ValueError) as error:
                _LOGGER.warning(f'Skipping softpatch {candidate}: {error!r}')
                target.close()
                continue

            try:
                current.seek(0)
                loaded.apply(current, target)
            except (PatchError, OSError, ValueError) as error:
                _LOGGER.warning(f'Skipping softpatch {candidate}: {error!r}')
                target.close()
                loaded.close()
                continue

            _LOGGER.info(f'Softpatching {path} with {candidate}')
            target.seek(0)
            applied.append(loaded)

            if current is not source:
                current.close()

            current = target
            break
        else:
            break

    return tuple(applied), current


def load_patch(path: Path | FileObjectInfo, cls: _RegisteredPatchFormat, *, limits: PatchLimits = DEFAULT_LIMITS) -> Patch:
    '''Load a patch from a given path using the given resource `limits`.

       Each call returns a new Patch object, which is owned by the
       caller and should be closed when no longer needed.

       Raises UnreadablePatch if `cls` is a format that can only be
       detected and not read.'''
    if isinstance(cls, CompoundFormat):
        try:
            cls = cls.select_format(path)
        except InvalidFormat as error:
            raise InvalidPatch(f'File does not match {cls.META.name}') from error

    if not issubclass(cls, Patch):
        raise UnreadablePatch(f'{cls.META.name} files can be detected but not read')

    return cls(path, limits=limits)



__all__: Final = (
    'AutopatchCandidates',
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_MIN_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'ApplyFailed',
    'apply_autopatches',
    'aps',
    'autopatch_candidates',
    'autopatch_extensions',
    'autopatch_names',
    'bps',
    'bsdiff',
    'CreatablePatch',
    'DEFAULT_LIMITS',
    'GenerateFlag',
    'GenerateProgress',
    'generation_observer',
    'get_autopatches',
    'InvalidPatch',
    'InvalidSource',
    'ips',
    'load_patch',
    'observe_generation',
    'observe_patching',
    'patch_extensions',
    'patch_stage',
    'Patch',
    'PatchError',
    'PatchFormat',
    'PatchLimits',
    'pmsr',
    'ppf',
    'REGISTRY',
    'report_generated',
    'rup',
    'UnreadablePatch',
    'ups',
    'vcdiff',
    'xdelta1',
    'PatchStage',
    'PatchProgress',
)
