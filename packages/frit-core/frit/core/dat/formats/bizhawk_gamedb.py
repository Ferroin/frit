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
   described for frit.core.dat.formats._bizhawk._STATUSES, and is empty for a good dump.

   The hash is usually that of the ROM data as BizHawk loads it, but for
   some systems it is a hash defined by BizHawk instead, which is listed
   in frit.core.dat.formats._bizhawk._CUSTOM_HASH_SYSTEMS.

   BizHawk keeps one record for each hash, ignoring any prefix and case,
   so a record replaces any earlier record with the same hash, including
   records read from other files. A file that is not found when included
   with `#include` is reported, and one included with `#includeuser`, or
   from a file that was, is silently skipped.'''


from typing import TYPE_CHECKING

from frit.core.dat.base import FileDatabase
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata

lazy from ._bizhawk import GameDBReader, is_record, split_lines, valid_record

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.types.file import ROBinary
    from frit.core.util import PathDependency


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
       `status`, using the names in frit.core.dat.formats._bizhawk._STATUSES, and the optional fields that
       are not empty as `notes`, `metadata`, `region`, and `core`. For the
       systems in frit.core.dat.formats._bizhawk._CUSTOM_HASH_SYSTEMS, the file has no hashes, and the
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
        lines = split_lines(head) if complete else split_lines(head)[:-1]
        record = next((line for line in lines if is_record(line)), None)

        if record is not None:
            return valid_record(record.split('\t'))

        return complete and any(line[:8].lower() == '#include' for line in lines)

    @property
    def dependencies(self: Self) -> tuple[PathDependency, ...]:
        '''The files included by the database, directly or through other included files, as described for FileDatabase.'''
        len(self)
        return self.__dependencies

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        return DatabaseMetadata()

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        reader = GameDBReader(self.path.parent, self.skip_container_formats)
        reader.read(file.read(), self.path, (self.path,), user=False)
        self.__dependencies = tuple(reader.dependencies)
        return tuple(reader.records.values())


#: The formats provided by this module.
FORMATS: Final = (
    BizHawkGameDB,
)

__all__: Final = (
    'BizHawkGameDB',
)
