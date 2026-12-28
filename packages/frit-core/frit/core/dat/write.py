# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writing ROM databases as DAT files, and converting them between DAT formats.

   A DAT format that can be written is a subclass of both
   frit.core.dat.base.FileDatabase and WritableDatabase, which implements
   WritableDatabase._write(). Any ROM database can be written in such a
   format with WritableDatabase.write(), or written to a new file with
   convert_database(). The databases of a collection, such as the parsed
   data of a managed database, are written to a directory with
   convert_collection().

   Only the entries that can be matched by the data of their files are
   written: by default, those with at least one file that has a size or one
   of the hashes in frit.core.dat.types.FILE_HASHES. Other entries, such as
   those identified only by a hash computed by an emulator, are left out.
   A format MAY widen this check by overriding
   WritableDatabase._writable_entry().

   The entries written can also be selected with a
   frit.core.dat.filter.EntryFilter. When it rejects the parent of clones
   that it passes, the first of those clones becomes their parent, as igir
   does, as described for filter_entries().

   Data that the target format cannot hold, or can only hold in a changed
   form, is recorded as a WriteLoss in the WriteReport returned for each
   database written, so that callers can tell what a conversion lost. When
   `strict` is True, any loss raises DATWriteLossError instead, and no file
   is written.

   Databases in formats internal to frit, which are marked with the
   `internal` class parameter of FileDatabase, are not meant to be
   converted. check_source_format() raises DATConversionError for them,
   and for formats that are not registered at all. Formats are checked by
   ID rather than by the class of the database being written, as the
   parsed data of managed databases is always held in the internal frit
   DAT cache format, whatever format it was read from.'''

import contextlib
import os
import re

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from enum import Enum, StrEnum, unique
from typing import TYPE_CHECKING, cast
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

from frit.core.types.exceptions import FRITException
from frit.core.types.info import ObjectInfo
lazy from frit.core.util import new_output, publish_outputs, refuse_existing_path

from .types import FILE_HASHES, MATCH_HASHES
lazy from .registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from typing import Final, Self

    from frit.core.file.node import CreateFlagValue
    from frit.core.types.file import WRBinary
    from frit.core.types.info import InfoDict, InfoProp

    from .base import FileDatabase, ROMDatabase, _DatabaseMeta
    from .filter import EntryFilter
    from .types import DatabaseEntry, DatabaseMetadata

_UNSAFE_NAME: Final = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
#: Device names that Windows reserves in every directory, whatever extension follows them, as Python's ntpath.isreserved() lists them.
_RESERVED_NAMES: Final = frozenset({
    'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$',
    *(f'{device}{suffix}' for device in ('COM', 'LPT') for suffix in '123456789\u00b9\u00b2\u00b3'),
})


@unique
class LossKind(StrEnum):
    '''The kind of a loss recorded when writing a ROM database.

       `OMITTED_ENTRY` is an entry that was left out. `DROPPED_FIELD` is
       data that the target format cannot hold, which was left out.
       `CHANGED_VALUE` is a value that was written in a changed form, such
       as with characters replaced. `MOVED_FIELD` is data that was written
       in a different place than it was read from, so that it will not be
       read back in the same place.'''
    OMITTED_ENTRY = 'omitted-entry'
    DROPPED_FIELD = 'dropped-field'
    CHANGED_VALUE = 'changed-value'
    MOVED_FIELD = 'moved-field'


@dataclass(kw_only=True, frozen=True, slots=True)
class WriteLoss(ObjectInfo):
    '''Data lost or changed when writing a ROM database.

       `field` names the data affected, such as `support` or
       `extra.release`, and `detail` describes what happened to it. `entry`
       and `item` are the names of the entry and file it belongs to, if
       any; both are None for the metadata of the database.'''
    kind: LossKind
    field: str
    detail: str
    entry: str | None = None
    item: str | None = None

    @property
    def info(self: Self) -> InfoDict:
        return {
            'kind': self.kind,
            'field': self.field,
            'detail': self.detail,
            'entry': self.entry,
            'item': self.item,
        }

    def __str__(self: Self) -> str:
        where = ''.join(f'{label} {name!r}: ' for label, name in (('entry', self.entry), ('file', self.item)) if name is not None)
        return f'{where}{self.field}: {self.detail}'


@dataclass(kw_only=True, frozen=True, slots=True)
class WriteReport(ObjectInfo):
    '''The result of writing a ROM database.

       `format` is the ID of the format written, `name` the name of the
       database, `entries` the number of entries written, `filtered` the
       number of entries left out by an entry filter, and `losses` the data
       lost or changed, in the order it was found. `path` is the file
       written, if it was written to a file.'''
    format: str
    name: str
    entries: int
    filtered: int = 0
    losses: tuple[WriteLoss, ...] = ()
    path: Path | None = None

    @property
    def info(self: Self) -> InfoDict:
        return {
            'format': self.format,
            'name': self.name,
            'path': self.path,
            'entries': self.entries,
            'filtered': self.filtered,
            'losses': tuple(loss.info for loss in self.losses),
        }

    def to_file(self: Self, path: Path, /) -> WriteReport:
        '''Return a copy of the report for a database written to the file `path`.'''
        return replace(self, path=path)


class DATConversionError(FRITException):
    '''Raised when a ROM database cannot be converted to a DAT format.'''


class DATWriteLossError(DATConversionError):
    '''Raised when writing a ROM database would lose data and losses are not allowed.

       `report` is the report of the write, with the losses that caused it
       to fail. Nothing is written to a file when this is raised.'''

    def __init__(self: Self, report: WriteReport, /) -> None:
        losses = '; '.join(map(str, report.losses[:5]))
        more = f' (and {len(report.losses) - 5} more)' if len(report.losses) > 5 else ''
        super().__init__(f'Writing {report.name} as {report.format} would lose data: {losses}{more}')
        self.report = report

    def __reduce__(self: Self) -> tuple[type[Self], tuple[WriteReport], dict[str, object] | None]:
        return type(self), (self.report,), self.__dict__ or None


class LossRecorder:
    '''Collects the losses found while writing a ROM database.

       A recorder belongs to a single write, and is not meant to be used
       from several threads at once.'''
    __slots__ = ('__losses',)

    def __init__(self: Self) -> None:
        self.__losses: list[WriteLoss] = []

    @property
    def losses(self: Self) -> tuple[WriteLoss, ...]:
        '''The losses recorded so far, in the order they were recorded.'''
        return tuple(self.__losses)

    def record(self: Self, kind: LossKind, field: str, detail: str, /, *, entry: str | None = None, item: str | None = None) -> None:
        '''Record a loss, as described for WriteLoss.'''
        self.__losses.append(WriteLoss(kind=kind, field=field, detail=detail, entry=entry, item=item))


def scalar_text(value: InfoProp, /) -> str | None:
    '''Return the text written for a single extra value, or None if it is not a single value.

       Strings are returned as they are, booleans as `yes` or `no`, as DAT
       files spell them, enumeration members as their value, and integers
       and floats as their decimal representation. Other values, such as
       mappings, sequences, and sets, are not single values.'''
    match value:
        case str():
            return value
        case bool():
            return 'yes' if value else 'no'
        case Enum():
            return str(value.value)
        case int() | float():
            return str(value)
        case _:
            return None


def fallback_text(value: InfoProp, /) -> tuple[str, str]:
    '''Return the text written for a value that scalar_text() does not convert, with a description of the change.

       Binary values are written as hexadecimal, and other values as their
       string representation.'''
    if isinstance(value, bytes):
        return value.hex(), 'A binary value was written as hexadecimal'

    return str(value), f'A {type(value).__name__} value was written as text'


def writable_entry(entry: DatabaseEntry, /) -> bool:
    '''Return whether an entry can be written to a DAT file, as described for the module.'''
    return any(item.size is not None or any(name in item.hashes for name in FILE_HASHES) for item in entry.items)


def filter_entries(entries: Iterable[DatabaseEntry], entry_filter: EntryFilter, recorder: LossRecorder, /) -> tuple[list[DatabaseEntry], int]:
    '''Return the entries that pass a filter, in order, and the number of entries it rejected.

       The filter is applied once to each entry. When the filter rejects
       the parent of clones that it passes, they get the nearest ancestor
       that it passes as their parent, found by following the parents of
       the rejected entries. If there is none, the first of the clones
       descending from the same rejected entry becomes the parent of the
       others, and has no parent itself, as igir does for a parent and its
       clones. For each of these clones, the `merge` attributes of its
       files are removed, as they name files of the parent; its `romof`
       attribute, if it named the parent, names the new parent instead, or
       for an entry that has no parent any more, what the rejected entry
       it descends from named, if anything; and its `cloneofid` attribute
       names the ID of the new parent, or is removed if the new parent has
       no ID or the entry has no parent any more. Each of these changes is
       recorded with `recorder`.'''
    kept: list[DatabaseEntry] = []
    rejected: dict[str, DatabaseEntry] = {}
    count = 0

    for entry in entries:
        if entry_filter(entry):
            kept.append(entry)
        else:
            rejected[entry.name] = entry
            count += 1

    names = {entry.name: entry for entry in kept}
    roots: dict[str, DatabaseEntry] = {}

    for position, entry in enumerate(kept):
        old = rejected.get(entry.parent) if entry.parent is not None else None

        if old is None:
            continue

        # Follow the parents of the rejected entries, stopping at an entry that is not rejected, or at a loop.
        top = old
        seen = {old.name}

        while top.parent is not None and top.parent in rejected and top.parent not in seen:
            top = rejected[top.parent]
            seen.add(top.name)

        if top.parent is not None and top.parent in names:
            new: DatabaseEntry | None = names[top.parent]
        else:
            first = roots.setdefault(top.name, entry)
            new = None if first is entry else first

        kept[position] = _reparent(entry, old, top, new, recorder)

    return kept, count


def _reparent(
    entry: DatabaseEntry, old: DatabaseEntry, top: DatabaseEntry, new: DatabaseEntry | None, recorder: LossRecorder, /,
) -> DatabaseEntry:
    '''Return a clone whose rejected parent `old`, descending from the rejected entry `top`, is replaced by `new`.

       If `new` is None, the clone has no parent any more.'''
    extra = dict(entry.extra)
    why = f'the parent {old.name!r} was filtered out'

    def change(field: str, value: InfoProp | None) -> None:
        if value is None:
            del extra[field]
            recorder.record(LossKind.CHANGED_VALUE, f'extra.{field}', f'Removed because {why}', entry=entry.name)
        else:
            extra[field] = value
            recorder.record(LossKind.CHANGED_VALUE, f'extra.{field}', f'Changed to {value!r} because {why}', entry=entry.name)

    if extra.get('romof') == old.name:
        change('romof', top.extra.get('romof') if new is None else new.name)

    if 'cloneofid' in extra:
        change('cloneofid', None if new is None else new.identifiers.get('id'))

    items = []

    for item in entry.items:
        if 'merge' in item.extra:
            recorder.record(LossKind.CHANGED_VALUE, 'extra.merge', f'Removed because {why}', entry=entry.name, item=item.name)
            item = replace(item, extra=frozendict({k: v for k, v in item.extra.items() if k != 'merge'}))

        items.append(item)

    return replace(entry, parent=None if new is None else new.name, items=tuple(items), extra=frozendict(extra))


class WritableDatabase(ABC):
    '''Mixin for DAT formats that can be written.

       Subclasses MUST also subclass frit.core.dat.base.FileDatabase, which
       marks them as writable in their format metadata, and MAY declare
       flags for writing with its `write_flags` class parameter. They MUST
       implement _write(), and MAY override _writable_entry() to change
       which entries are written.'''
    __slots__ = ()

    @classmethod
    def check_flags(cls: type[WritableDatabase], flags: Mapping[str, CreateFlagValue]) -> frozendict[str, CreateFlagValue]:
        '''Validate flags for writing against those declared by the format.

           Returns the flags with defaults filled in for those not given.
           Raises ValueError for flags the format does not declare, values
           that are not exactly of the declared type, and string values
           that are not among the declared choices.'''
        meta = cls._meta()
        ret = {name: flag.default for name, flag in meta.write_flags.items()}

        for name, value in flags.items():
            flag = meta.write_flags.get(name)

            if flag is None:
                raise ValueError(f'Unknown flag {name!r} for {meta.id} DAT files')

            if type(value) is not flag.type:
                raise ValueError(f'Flag {name!r} for {meta.id} DAT files must be of type {flag.type.__name__}')

            if flag.choices and value not in flag.choices:
                raise ValueError(f'Flag {name!r} for {meta.id} DAT files must be one of: {", ".join(flag.choices)}')

            ret[name] = value

        return frozendict(ret)

    @classmethod
    def stored_hashes(cls: type[WritableDatabase]) -> frozenset[str]:
        '''Return which of the MATCH_HASHES the format can hold for a file, so that they have the same meaning when they are read back.

           The default implementation returns all of them.'''
        return frozenset(MATCH_HASHES)

    @classmethod
    def _writable_entry(cls: type[WritableDatabase], entry: DatabaseEntry, /) -> bool:
        '''Return whether an entry is written, which by default is decided by writable_entry().'''
        return writable_entry(entry)

    @classmethod
    def _meta(cls: type[WritableDatabase]) -> _DatabaseMeta:
        return cast('type[FileDatabase]', cls).META

    @classmethod
    def write(
        cls: type[WritableDatabase],
        database: ROMDatabase,
        target: WRBinary,
        /,
        flags: Mapping[str, CreateFlagValue] = frozendict(),
        *,
        strict: bool = False,
        entry_filter: EntryFilter | None = None,
    ) -> WriteReport:
        '''Write a ROM database in the format to a binary stream.

           If `entry_filter` is given, only the entries that pass it are
           written, as described for filter_entries(). Entries that cannot
           be written, as decided by _writable_entry(), are left out.
           `flags` are checked with check_flags(). Raises
           DATWriteLossError if `strict` is True and any data is lost, after
           the database has been written to `target`, and ValueError for
           invalid flags. Entries left out by the filter are not a loss.'''
        checked = cls.check_flags(flags)
        recorder = LossRecorder()
        entries = []
        selected, filtered = (list(database), 0) if not entry_filter else filter_entries(database, entry_filter, recorder)

        for entry in selected:
            if cls._writable_entry(entry):
                entries.append(entry)
            else:
                recorder.record(LossKind.OMITTED_ENTRY, 'items', 'No file has a size or a hash of its data', entry=entry.name)

        cls._write(database.metadata, entries, target, checked, recorder)
        report = WriteReport(format=cls._meta().id, name=database.name, entries=len(entries), filtered=filtered, losses=recorder.losses)

        if strict and report.losses:
            raise DATWriteLossError(report)

        return report

    @classmethod
    @abstractmethod
    def _write(
        cls: type[WritableDatabase],
        metadata: DatabaseMetadata,
        entries: Sequence[DatabaseEntry],
        target: WRBinary,
        flags: frozendict[str, CreateFlagValue],
        recorder: LossRecorder,
        /,
    ) -> None:
        '''Write the metadata and entries of a database to a binary stream.

           `flags` holds every declared flag, with defaults filled in. Data
           that cannot be written as it is MUST be recorded with
           `recorder`.'''


def writable_format(fmt: str, /) -> type[WritableDatabase]:
    '''Return the registered DAT format with the given ID or alias, which MUST be writable.

       Raises DATConversionError if there is no such format, or if it
       cannot be written.'''
    if fmt not in DATABASE_REGISTRY:
        raise DATConversionError(f'{fmt} is not a recognized DAT format')

    cls = DATABASE_REGISTRY[fmt]

    if not issubclass(cls, WritableDatabase):
        raise DATConversionError(f'{cls.META.id} DAT files cannot be written')

    return cls


def check_source_format(fmt: str, /) -> None:
    '''Check that databases read from the DAT format with the given ID or alias can be converted.

       Raises DATConversionError if the format is not registered, or if
       it is internal to frit.'''
    if fmt not in DATABASE_REGISTRY:
        raise DATConversionError(f'{fmt} is not a recognized DAT format, so it cannot be converted')

    meta = DATABASE_REGISTRY[fmt].META

    if meta.internal:
        raise DATConversionError(f'{meta.name} files are internal to FRIT, and cannot be converted')


def convert_database(
    database: ROMDatabase,
    fmt: type[WritableDatabase],
    path: Path,
    /,
    flags: Mapping[str, CreateFlagValue] = frozendict(),
    *,
    strict: bool = False,
    entry_filter: EntryFilter | None = None,
) -> WriteReport:
    '''Write a ROM database in a DAT format to a new file.

       The file is written under a temporary name beside `path` and only
       moved into place once it has been written completely, without
       replacing an existing file, so that it is never seen partly
       written. Raises FileExistsError if `path` exists, and
       DATWriteLossError, without writing the file, if `strict` is True and
       any data would be lost. Only the entries that pass `entry_filter`
       are written, as described for WritableDatabase.write(). The format
       of the database is not checked; call check_source_format() with the
       format it was read from first.'''
    with new_output(path) as target:
        report = fmt.write(database, target, flags, strict=strict, entry_filter=entry_filter)

    return report.to_file(path)


def portable_component(name: str, /) -> str:
    '''Return `name` changed so that it can be used as the name of a file or directory on every platform.

       Characters that cannot be used in file names on some platform are
       replaced with `_`, and trailing dots and spaces are removed. Names
       that Windows reserves for devices, such as `NUL` or `com1.v2`, get
       `_` appended to the device name, as Windows ignores what follows
       it. The result is empty if nothing else is left of the name. Its
       length is not limited.'''
    component = _UNSAFE_NAME.sub('_', name).rstrip('. ')
    device, dot, rest = component.partition('.')
    return f'{device}_{dot}{rest}' if device.rstrip(' ').upper() in _RESERVED_NAMES else component


def output_name(name: str, extension: str, used: set[str], /) -> str:
    '''Return a file name for a database named `name`, with the given extension, that is not in `used`.

       The name is made safe for every platform with portable_component().
       A name already in `used`, compared without regard to case, gets `-N`
       appended, with the lowest positive integer N that makes it unused.
       The name returned is added to `used`, in lowercase.'''
    stem = portable_component(name) or 'database'
    candidate = f'{stem}{extension}'
    number = 1

    while candidate.lower() in used:
        candidate = f'{stem}-{number}{extension}'
        number += 1

    used.add(candidate.lower())
    return candidate


def output_extension(fmt: type[WritableDatabase], /) -> str:
    '''Return the extension that files written in a DAT format are named with, as DATABASE_REGISTRY.output_extension() does.'''
    return DATABASE_REGISTRY.output_extension(cast('type[FileDatabase]', fmt))


def output_file(path: Path, name: str, fmt: type[WritableDatabase], /) -> Path:
    '''Return the file to write a ROM database named `name` in a DAT format to, given the output `path`.

       If `path` is an existing directory, the file is inside it, named
       after the database with output_name() and output_extension().
       Otherwise it is `path` itself.'''
    if not path.is_dir():
        return path

    return path / output_name(name, output_extension(fmt), set())


def convert_collection(
    databases: Iterable[ROMDatabase],
    fmt: type[WritableDatabase],
    directory: Path,
    /,
    flags: Mapping[str, CreateFlagValue] = frozendict(),
    *,
    strict: bool = False,
    entry_filter: EntryFilter | None = None,
    names: Iterable[str] | None = None,
) -> tuple[WriteReport, ...]:
    '''Write each of a collection of ROM databases in a DAT format to its own new file in a directory.

       The directory is created if it does not exist. Each database is
       written as with convert_database() to a file named after the
       database with output_name(), using output_extension(). If `names` is
       given, it holds the name of the file for each database instead, and
       ValueError is raised if two of them are equal without regard to case.
       Each database is then only taken from `databases` once the one before
       it has been written, so an iterator can make them as they are needed.
       FileExistsError is raised before anything is written if any of
       these files exists. Every database is written to a temporary
       directory inside the directory first, and the files are only moved
       into place once all of them have been written, so that if any
       database fails, such as with DATWriteLossError when `strict` is
       True, none of the files is left in place. A directory created by
       the call is then removed again. Only the entries that pass
       `entry_filter` are written.'''
    extension = output_extension(fmt)

    if names is None:
        used: set[str] = set()
        databases = tuple(databases)
        paths = tuple(directory / output_name(database.name, extension, used) for database in databases)
    else:
        paths = tuple(directory / name for name in names)

        if len({path.name.lower() for path in paths}) != len(paths):
            raise ValueError('The names of the files have to be different, without regard to case')

    for path in paths:
        refuse_existing_path(path)

    created = not os.path.lexists(directory)
    directory.mkdir(parents=True, exist_ok=True)

    try:
        with TemporaryDirectory(prefix='.frit-', dir=directory) as staging:
            reports = []

            for database, path in zip(databases, paths, strict=True):
                with (Path(staging) / path.name).open('xb') as target:
                    report = fmt.write(database, target, flags, strict=strict, entry_filter=entry_filter)

                reports.append(report.to_file(path))

            publish_outputs(Path(staging), directory)
    except BaseException:
        if created:
            with contextlib.suppress(OSError):
                directory.rmdir()

        raise

    return tuple(reports)


__all__: Final = (
    'DATConversionError',
    'DATWriteLossError',
    'LossKind',
    'LossRecorder',
    'WritableDatabase',
    'WriteLoss',
    'WriteReport',
    'check_source_format',
    'convert_collection',
    'convert_database',
    'fallback_text',
    'filter_entries',
    'output_extension',
    'output_file',
    'output_name',
    'portable_component',
    'scalar_text',
    'writable_entry',
    'writable_format',
)
