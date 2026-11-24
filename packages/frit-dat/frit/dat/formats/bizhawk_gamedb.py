# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BizHawk game database files.

   BizHawk identifies ROMs with a set of text files named `gamedb*.txt`,
   which it reads one line at a time. Lines may end with LF, CR, or CRLF.
   Lines starting with `;` are comments, and lines starting with `#` are
   directives, of which only `#include` and `#includeuser` are defined;
   they name another game database file to read at that point, relative
   to the directory holding the database BizHawk was asked to load. Lines
   holding only whitespace are ignored.

   Every other line is a record of tab-separated fields, of which the
   first four are required: the hash of the ROM, its status, its name,
   and the ID of its system. They may be followed by a note, a list of
   options for the emulator cores (called metadata by BizHawk), a region,
   and the core to use for the ROM, and any fields after these are
   ignored. The hash is a SHA-1, MD5, or CRC32 hash in hexadecimal, as
   BizHawk looks up ROMs by these, optionally preceded by the name of its
   algorithm and a colon, such as `sha1:`. The status is a single letter,
   described for _STATUSES, and is empty for a good dump.

   The hash is usually that of the ROM data as BizHawk loads it, but for
   some systems it is a hash defined by BizHawk instead, which is listed
   in _CUSTOM_HASH_SYSTEMS.

   BizHawk keeps one record for each hash, ignoring any prefix and case,
   so a record replaces any earlier record with the same hash, including
   records read from other files. A file that is not found when included
   with `#include` is reported, and one included with `#includeuser`, or
   from a file that was, is silently skipped.'''

import logging
import re

from typing import TYPE_CHECKING

from frit.dat.base import FileDatabase
from frit.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, normalize_hashes
lazy from frit.core.file import open_file
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.types.format import InvalidFormat
lazy from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from frit.core.types.file import ROBinary
    from frit.core.util import PathDependency

_LOGGER: Final = logging.getLogger(__name__)

_STATUSES: Final = frozendict({
    'B': ('bad', DumpStatus.BAD),
    'V': ('bad', DumpStatus.BAD),
    'T': ('translated', DumpStatus.GOOD),
    'O': ('overdump', DumpStatus.GOOD),
    'I': ('bios', DumpStatus.GOOD),
    'D': ('homebrew', DumpStatus.GOOD),
    'H': ('hack', DumpStatus.GOOD),
    'U': ('unknown', DumpStatus.GOOD),
})
'''The status letters of records, with the status names reported for them and the dump status of their files.

   Any other value, including an empty one, marks a good dump. BizHawk
   gives no meaning for `V` other than a bad dump.'''

_GOOD: Final = ('good', DumpStatus.GOOD)
'''The status name and dump status of records whose status is not in _STATUSES.'''

_HASH_LENGTHS: Final = frozendict({8: 'crc32', 32: 'md5', 40: 'sha1'})
'''The names of the hashes in records by their lengths in hexadecimal digits.'''

_CUSTOM_HASH_SYSTEMS: Final = frozenset({'3DS', 'PSX'})
'''The IDs of the systems whose records hold a hash defined by BizHawk instead of a hash of the data of the ROM.

   For PlayStation discs this is a CRC32 of the table of contents and the
   first 26 sectors, and for Nintendo 3DS ROMs it is a hash of selected
   parts of the ROM. These are recorded as the `bizhawk_hash` identifier
   of the entry instead of as a hash of its file.'''

_EXTRA_FIELDS: Final = ('notes', 'metadata', 'region', 'core')
'''The names of the optional fields of a record, in order, as recorded in the extra data of its entry.'''

_REQUIRED_FIELDS: Final = 4
_BOM: Final = b'\xef\xbb\xbf'
_LINES: Final = re.compile(r'\r\n|\r|\n')
_HASH: Final = re.compile(r'(?:(?P<algorithm>[a-zA-Z0-9]+):)?(?P<value>[0-9a-fA-F]+)')
_SEPARATORS: Final = re.compile(r'[/\\]')
_INCLUDE: Final = '#include'
_INCLUDE_USER: Final = '#includeuser'


def _lines(data: bytes) -> list[str]:
    '''Split a game database file into lines.

       The file is decoded as UTF-8 without any byte order mark, and
       invalid sequences are replaced, as BizHawk does when reading it.'''
    return _LINES.split(data.removeprefix(_BOM).decode('utf-8', errors='replace'))


def _is_record(line: str) -> bool:
    '''Return False if a line is a comment, a directive, or holds only whitespace.'''
    return not line.startswith((';', '#')) and bool(line.strip())


def _hash(field: str) -> tuple[str, str] | None:
    '''Return the name and value of the hash in the first field of a record, or None if it is not valid.

       The value must have the length of one of the hashes in
       _HASH_LENGTHS, and of the named hash if an algorithm is named.'''
    match = _HASH.fullmatch(field)

    if match is None:
        return None

    name = _HASH_LENGTHS.get(len(match['value']))
    algorithm = match['algorithm']

    return None if name is None or (algorithm is not None and algorithm.lower() != name) else (name, match['value'])


def _valid(fields: list[str]) -> bool:
    '''Return True if the fields of a record have a valid hash, a name, and a system ID.'''
    return len(fields) >= _REQUIRED_FIELDS and _hash(fields[0]) is not None and bool(fields[2]) and bool(fields[3])


def _entry(line: str, where: str) -> tuple[str, DatabaseEntry]:
    '''Parse one record into an entry with one file, as described for BizHawkGameDB.

       Returns the hash of the record, in lowercase, with the entry.
       `where` names the line in error messages.'''
    fields = line.split('\t')

    if len(fields) < _REQUIRED_FIELDS:
        raise InvalidFormat(f'Expected at least {_REQUIRED_FIELDS} fields on {where}, found {len(fields)}')

    parsed = _hash(fields[0])

    if parsed is None:
        raise InvalidFormat(f'Invalid hash {fields[0]!r} on {where}')

    if not fields[2]:
        raise InvalidFormat(f'Missing name on {where}')

    if not fields[3]:
        raise InvalidFormat(f'Missing system on {where}')

    hash_name, value = parsed
    status, dump_status = _STATUSES.get(fields[1].strip(), _GOOD)
    name, system = fields[2], fields[3]
    custom = system in _CUSTOM_HASH_SYSTEMS
    extra = {
        'system': system,
        'status': status,
        **{key: field for key, field in zip(_EXTRA_FIELDS, fields[_REQUIRED_FIELDS:], strict=False) if field},
    }

    return value.lower(), DatabaseEntry(
        name=name,
        items=(EntryItem(
            name=name,
            hashes=frozendict() if custom else normalize_hashes({hash_name: value}),
            dump_status=dump_status,
        ),),
        identifiers=frozendict({'bizhawk_hash': value.lower()}) if custom else frozendict(),
        extra=frozendict(extra),
    )


class _Reader:
    '''Reads the records of a game database and the files it includes, as described for BizHawkGameDB.

       `root` is the directory included files are found in. `records` maps
       the hashes of the records read to their entries, in the order of
       the last record for each, and `dependencies` holds the included
       files with their fingerprints when they were looked for. Instances
       are not meant to be used from several threads at once.'''
    __slots__ = ('dependencies', 'records', 'root', 'skip_container_formats')

    def __init__(self: Self, root: Path, skip_container_formats: frozenset[str]) -> None:
        self.root = root
        self.skip_container_formats = skip_container_formats
        self.records: dict[str, DatabaseEntry] = {}
        self.dependencies: dict[PathDependency, None] = {}

    def read(self: Self, data: bytes, path: Path, stack: tuple[Path, ...], /, *, user: bool) -> None:
        '''Read the records of the file at `path`, holding `data`, and of the files it includes.

           `stack` holds `path` and the files that included it, and `user`
           is True if the file was included with `#includeuser`, directly
           or through the files that included it.'''
        for number, line in enumerate(_lines(data), 1):
            where = f'line {number} of {path}'

            if line.startswith('#'):
                self.__include(line, where, stack, user=user)
            elif _is_record(line):
                key, entry = _entry(line, where)
                self.records.pop(key, None)
                self.records[key] = entry

    def __include(self: Self, line: str, where: str, stack: tuple[Path, ...], /, *, user: bool) -> None:
        '''Read the file included by a directive, if it is an include directive.'''
        if line[:len(_INCLUDE_USER)].lower() == _INCLUDE_USER:
            name, user = line[len(_INCLUDE_USER):].lstrip(), True
        elif line[:len(_INCLUDE)].lower() == _INCLUDE:
            name = line[len(_INCLUDE):].lstrip()
        else:
            return

        parts = _SEPARATORS.split(name)

        # Included files are looked for below the root only, so that a database cannot read files elsewhere.
        if any(part in ('', '.', '..') or ':' in part for part in parts):
            raise InvalidFormat(f'Invalid included file {name!r} on {where}')

        target = self.root.joinpath(*parts)

        if target in stack:
            raise InvalidFormat(f'{target} is included by itself on {where}')

        self.dependencies[(target, path_fingerprint(target))] = None

        try:
            with open_file(target, skip_container_formats=self.skip_container_formats) as info:
                data = info.file.read()
        except (FRITException, OSError, ValueError) as exc:
            reason = str(exc) or type(exc).__name__

            if user:
                _LOGGER.debug(f'Skipping game database {target} included on {where}: {reason}')
            else:
                _LOGGER.warning(f'Could not read game database {target} included on {where}: {reason}')

            return

        self.read(data, target, (*stack, target), user=user)


class BizHawkGameDB(
    FileDatabase,
    name='BizHawk game database',
    id='bizhawk-gamedb',
    file_extensions=frozenset({'.txt'}),
):
    '''A BizHawk game database file, as described for the module.

       Each record is one entry with one file, both named after the name
       in the record. The file has the hash given in the record, and is a
       bad dump if the status of the record says so. The ID of the system
       is recorded as the `system` extra data of the entry, the status as
       `status`, using the names in _STATUSES, and the optional fields that
       are not empty as `notes`, `metadata`, `region`, and `core`. For the
       systems in _CUSTOM_HASH_SYSTEMS, the file has no hashes, and the
       hash is recorded as the `bizhawk_hash` identifier of the entry
       instead.

       Comments, directives other than includes, and lines holding only
       whitespace are ignored. Included files are read where they are
       included, from the directory holding the database, or a
       subdirectory of it, and are listed in `dependencies`. As BizHawk
       keeps only the last record for each hash, so does the database, in
       the order of these last records. Including a file that is already
       being read, or a file outside of the directory, is an error. Game
       database files have no metadata, so the database is named after the
       file.'''
    __slots__ = ('__dependencies',)

    @classmethod
    def _probe(cls: type[BizHawkGameDB], head: bytes) -> bool:
        '''Return True if the first record in the file is valid, or the file has no records but includes another file.

           Only complete lines are considered, and a file without records
           is only matched if `head` holds all of it.'''
        complete = len(head) < cls.PROBE_SIZE
        lines = _lines(head) if complete else _lines(head)[:-1]
        record = next((line for line in lines if _is_record(line)), None)

        if record is not None:
            return _valid(record.split('\t'))

        return complete and any(line[:8].lower() == '#include' for line in lines)

    @property
    def dependencies(self: Self) -> tuple[PathDependency, ...]:
        '''The files included by the database, directly or through other included files, as described for FileDatabase.'''
        len(self)
        return self.__dependencies

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        return DatabaseMetadata()

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        reader = _Reader(self.path.parent, self.skip_container_formats)
        reader.read(file.read(), self.path, (self.path,), user=False)
        self.__dependencies = tuple(reader.dependencies)
        return tuple(reader.records.values())


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    BizHawkGameDB,
)

__all__: Final = (
    'BizHawkGameDB',
)
