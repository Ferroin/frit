# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.native.archive._archive.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import _interpreters
lazy import os
lazy import subprocess
lazy import sys
lazy import tarfile

lazy from hashlib import sha256
lazy from io import BytesIO
lazy from threading import Thread
lazy from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

lazy from frit.native.archive import FILTERS, FORMATS, LIBARCHIVE_VERSION, LIBRARY_VERSIONS, ArchiveError, ArchiveReader, Entry, is_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Literal, Self

MEMBERS: Final = (
    ('first.bin', bytes(range(0x100)) * 0x40),
    ('dir/second.txt', b'second member\n'),
    ('dir/ünicøde.dat', b''),
    ('last.bin', b'\xa5' * 0x30_0000),
)


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    '''A ZIP archive holding MEMBERS in order, preceded by a directory entry.'''
    path = tmp_path / 'members.zip'

    with ZipFile(path, mode='x', compression=ZIP_DEFLATED) as target:
        target.mkdir('dir')

        for name, data in MEMBERS:
            target.writestr(name, data)

    return path


class FailingSource:
    '''A source that serves an archive until told to fail.'''
    __slots__ = ('data', 'fail_read', 'fail_seek', 'wrong_type')

    def __init__(self: Self, data: bytes) -> None:
        self.data = BytesIO(data)
        self.fail_read = False
        self.fail_seek = False
        self.wrong_type = False

    def read(self: Self, size: int = -1, /) -> bytes:
        if self.fail_read:
            raise LookupError('simulated read failure')

        if self.wrong_type:
            return 'text'  # type: ignore[return-value]

        return self.data.read(size)

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        # Rewinding to the start is done by the reader itself, so it is let through to reach the seeks done by libarchive.
        if self.fail_seek and (offset, whence) != (0, 0):
            raise LookupError('simulated seek failure')

        return self.data.seek(offset, whence)


def test_constants(vendored_version_file: Path) -> None:
    '''The vendored libarchive MUST be the one in use, and the required formats and filters MUST be offered.'''
    number = int(vendored_version_file.read_text().strip().rstrip('abcdefghijklmnopqrstuvwxyz'))

    assert LIBARCHIVE_VERSION == f'{number // 1_000_000}.{number // 1_000 % 1_000}.{number % 1_000}'
    assert {'7zip', 'iso9660', 'rar', 'zip'} <= FORMATS
    assert {'bzip2', 'gzip', 'xz', 'zstd'} <= FILTERS


def test_library_versions() -> None:
    '''Every compression library MUST be linked in, as libarchive otherwise falls back to running external programs.'''
    assert set(LIBRARY_VERSIONS) == {'bzlib', 'liblzma', 'libzstd', 'zlib'}
    assert all(isinstance(version, str) and version[0].isdecimal() for version in LIBRARY_VERSIONS.values())

    with pytest.raises(TypeError):
        LIBRARY_VERSIONS['zlib'] = None  # type: ignore[index]


@pytest.mark.parametrize('mode, filter', (
    ('bz2', 'bzip2'),
    ('gz', 'gzip'),
    ('xz', 'xz'),
    ('zst', 'zstd'),
))
def test_filters(tmp_path: Path, mode: str, filter: str) -> None:
    '''Data compressed with each of the linked compression libraries MUST be readable.'''
    path = tmp_path / f'data.tar.{mode}'
    data = bytes(range(0x100)) * 0x100

    with tarfile.open(path, mode=f'x:{mode}') as target:  # type: ignore[call-overload]
        member = tarfile.TarInfo('data.bin')
        member.size = len(data)
        target.addfile(member, BytesIO(data))

    assert not is_archive(path, formats=('tar',))

    with ArchiveReader(path, formats=('tar',), filters=(filter,)) as reader:
        assert reader.seek_entry('data.bin').size == len(data)
        assert reader.read() == data


def test_entries(archive: Path) -> None:
    '''Iteration MUST yield every entry in order with its metadata.'''
    with ArchiveReader(archive, formats=('zip',)) as reader:
        assert reader.entry is None
        entries = tuple(reader)
        assert reader.entry is None
        assert reader.next_entry() is None

    assert tuple(e.index for e in entries) == tuple(range(len(MEMBERS) + 1))
    assert tuple(e.pathname for e in entries) == ('dir/',) + tuple(name for name, _ in MEMBERS)
    assert tuple(e.size for e in entries[1:]) == tuple(len(data) for _, data in MEMBERS)
    assert entries[0].is_dir and not entries[0].is_file and not entries[0].is_symlink
    assert all(e.is_file and not e.is_dir and not e.is_symlink for e in entries[1:])
    assert all(e.symlink_target is None for e in entries)
    assert all(isinstance(e.mtime_ns, int) for e in entries)
    assert all(e.mode for e in entries)
    assert repr(entries[1]) == "<Entry 1: 'first.bin'>"


C_LOCALE_SCRIPT: Final = '''if True:
    import locale
    import sys
    from frit.native.archive import ArchiveReader

    class Failing:
        def read(self, size=-1, /):
            raise LookupError('simulated read failure')

        def seek(self, offset, whence=0, /):
            return 0

    def codeset():
        return locale.nl_langinfo(locale.CODESET) if hasattr(locale, 'nl_langinfo') else None

    before = codeset()
    with ArchiveReader(sys.argv[1], formats=('zip',)) as reader:
        names = [entry.pathname for entry in reader]
        assert codeset() == before
        reader.rewind()
        assert codeset() == before
    try:
        ArchiveReader(Failing(), formats=('zip',))
    except LookupError:
        pass
    assert codeset() == before
    print('\\n'.join(names))
'''


def test_entries_c_locale(archive: Path) -> None:
    '''Names that the character encoding of the locale cannot represent MUST be kept, without changing the locale.'''
    # Setting LC_ALL keeps Python from coercing the C locale to a UTF-8 one at startup.
    env = {**os.environ, 'LC_ALL': 'C', 'PYTHONIOENCODING': 'utf-8'}
    command = (sys.executable, '-I', '-c', C_LOCALE_SCRIPT, str(archive))
    result = subprocess.run(command, capture_output=True, encoding='utf-8', env=env, check=False)

    assert result.returncode == 0, result.stderr
    assert tuple(result.stdout.splitlines()) == ('dir/',) + tuple(name for name, _ in MEMBERS)


def test_entry_not_constructible() -> None:
    '''Entry objects MUST NOT be creatable outside of a reader.'''
    with pytest.raises(TypeError, match='only created by ArchiveReader'):
        Entry()


def test_read(archive: Path) -> None:
    '''Entry data MUST be readable in bounded pieces and as a whole.'''
    with ArchiveReader(archive, formats=('zip',)) as reader:
        with pytest.raises(ValueError, match='No current archive entry'):
            reader.read()

        entry = reader.seek_entry('first.bin')
        assert reader.entry is entry
        expected = MEMBERS[0][1]
        assert reader.read(0) == b''
        assert reader.read(0x10) == expected[:0x10]
        assert reader.read(len(expected)) == expected[0x10:]
        assert reader.read(0x10) == b''
        assert reader.read() == b''

        # Larger than the piece size used for unbounded reads.
        reader.seek_entry('last.bin')
        assert reader.read() == MEMBERS[3][1]


@pytest.mark.parametrize('order', (
    (0, 0),
    (3, 1, 1, 0, 2, 3),
    (2, 1, 0),
))
@pytest.mark.parametrize('by', ('name', 'index', 'entry'))
def test_seek_entry(archive: Path, order: tuple[int, ...], by: str) -> None:
    '''Entries MUST read correctly when read again, after later entries, and after earlier entries.'''
    with ArchiveReader(archive) as reader:
        entries = tuple(reader)[1:]

        for member in order:
            name, data = MEMBERS[member]
            keys: dict[str, int | str | Entry] = {'name': name, 'index': member + 1, 'entry': entries[member]}
            key = keys[by]
            entry = reader.seek_entry(key)
            assert entry.pathname == name
            # Seeking to the current entry before reading from it MUST NOT move.
            assert reader.seek_entry(key) is entry
            assert reader.read() == data, name


def test_seek_entry_errors(archive: Path) -> None:
    '''Selecting a missing entry MUST raise KeyError and leave no current entry.'''
    with ArchiveReader(archive) as reader:
        for key in ('missing', len(MEMBERS) + 1):
            reader.seek_entry('dir/second.txt')

            with pytest.raises(KeyError):
                reader.seek_entry(key)

            assert reader.entry is None

        with pytest.raises(KeyError):
            reader.seek_entry('missing')

        with pytest.raises(TypeError, match='not float'):
            reader.seek_entry(1.5)  # type: ignore[arg-type]

        assert reader.seek_entry('first.bin').index == 1


def test_rewind(archive: Path) -> None:
    '''Rewinding MUST restart iteration from the first entry.'''
    with ArchiveReader(archive) as reader:
        first = tuple(e.pathname for e in reader)
        reader.rewind()
        assert reader.entry is None
        assert tuple(e.pathname for e in reader) == first


def test_close(archive: Path) -> None:
    '''A closed reader MUST reject further use, and closing MUST be idempotent.'''
    reader = ArchiveReader(archive)
    reader.close()
    reader.close()
    assert reader.closed

    for call in (reader.next_entry, reader.read, reader.rewind, lambda: reader.seek_entry(0)):
        with pytest.raises(ValueError, match='closed archive'):
            call()


def test_stream_source(archive: Path) -> None:
    '''A stream source MUST be read from its start and MUST stay open when the reader is closed.'''
    source = BytesIO(archive.read_bytes())
    source.seek(0x20)

    with ArchiveReader(source, formats=('zip',), block_size=0x100) as reader:
        reader.seek_entry('dir/second.txt')
        assert reader.read() == MEMBERS[1][1]

    assert not source.closed


@pytest.mark.parametrize('kind', (str, bytes, Path))
def test_path_source(archive: Path, kind: Callable[[str], str | bytes | Path]) -> None:
    '''Every kind of path MUST be accepted.'''
    source = bytes(archive) if kind is bytes else kind(str(archive))

    with ArchiveReader(source) as reader:
        assert reader.seek_entry(2).pathname == 'dir/second.txt'


def test_invalid_arguments(archive: Path) -> None:
    '''Unsupported formats and filters, and unusable block sizes, MUST be rejected.'''
    with pytest.raises(ValueError, match="Unsupported libarchive format: 'bogus'"):
        ArchiveReader(archive, formats=('zip', 'bogus'))

    with pytest.raises(ValueError, match="Unsupported libarchive filter: 'bogus'"):
        ArchiveReader(archive, filters=('bogus',))

    with pytest.raises(ValueError, match='At least one libarchive format'):
        ArchiveReader(archive, formats=())

    with pytest.raises(ValueError, match='Block size'):
        ArchiveReader(archive, block_size=0)

    with pytest.raises(FileNotFoundError):
        ArchiveReader(archive.with_name('missing.zip'))


def test_every_format_and_filter(archive: Path) -> None:
    '''Every offered format and filter MUST be usable.'''
    with ArchiveReader(archive, formats=FORMATS, filters=FILTERS) as reader:
        assert reader.seek_entry('first.bin').size == len(MEMBERS[0][1])


def test_is_archive(archive: Path, tmp_path: Path) -> None:
    '''Detection MUST honor the requested formats and MUST propagate errors from the source.'''
    other = tmp_path / 'other.bin'
    other.write_bytes(b'This is not an archive of any kind.\n' * 0x40)

    assert is_archive(archive)
    assert is_archive(archive, formats=('zip',))
    assert is_archive(BytesIO(archive.read_bytes()), formats=('zip',))
    assert not is_archive(archive, formats=('7zip',))
    assert not is_archive(other)

    with pytest.raises(FileNotFoundError):
        is_archive(tmp_path / 'missing.zip')


def test_not_an_archive(tmp_path: Path) -> None:
    '''libarchive failures MUST be reported as ArchiveError.'''
    path = tmp_path / 'other.bin'
    path.write_bytes(b'This is not an archive of any kind.\n' * 0x40)

    with pytest.raises(ArchiveError, match='Unrecognized archive format') as raised:
        ArchiveReader(path)

    assert isinstance(raised.value, OSError)
    assert isinstance(raised.value.errno, int)


def test_corrupt_data(tmp_path: Path) -> None:
    '''Damaged entry data MUST raise ArchiveError instead of being returned.'''
    path = tmp_path / 'corrupt.zip'
    payload = b'payload that will be damaged' * 0x10

    with ZipFile(path, mode='x', compression=ZIP_STORED) as target:
        target.writestr('data.bin', payload)

    data = bytearray(path.read_bytes())
    offset = data.index(payload)
    data[offset] ^= 0xff

    with ArchiveReader(BytesIO(bytes(data)), formats=('zip',)) as reader:
        reader.seek_entry('data.bin')

        with pytest.raises(ArchiveError):
            reader.read()


@pytest.mark.parametrize('failure, error, match', (
    ('fail_read', LookupError, 'simulated read failure'),
    ('fail_seek', LookupError, 'simulated seek failure'),
    ('wrong_type', TypeError, 'returned str instead of bytes'),
))
def test_source_failure(archive: Path, failure: str, error: type[Exception], match: str) -> None:
    '''Exceptions raised by the source MUST propagate unchanged, both while opening and while reading.'''
    source = FailingSource(archive.read_bytes())

    with ArchiveReader(source, formats=('zip',), block_size=0x400) as reader:
        reader.seek_entry('last.bin')
        setattr(source, failure, True)

        with pytest.raises(error, match=match):
            reader.seek_entry('first.bin')
            reader.read()

    with pytest.raises(error, match=match):
        ArchiveReader(source, formats=('zip',))


def test_reentrant_use(archive: Path) -> None:
    '''Using a reader while it is already in use MUST raise instead of corrupting its state.'''
    class Reentrant(FailingSource):
        __slots__ = ('attempt',)

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.attempt: Callable[[], object] | None = None

        def read(self: Self, size: int = -1, /) -> bytes:
            if self.attempt is not None:
                self.attempt()

            return super().read(size)

    source = Reentrant(archive.read_bytes())

    with ArchiveReader(source, formats=('zip',), block_size=0x400) as reader:
        for attempt in (reader.next_entry, reader.read, reader.rewind, reader.close, lambda: reader.seek_entry('first.bin')):
            reader.rewind()
            reader.seek_entry('first.bin')
            source.attempt = attempt

            with pytest.raises(RuntimeError, match='already in use'):
                reader.seek_entry('last.bin')
                reader.read()

            source.attempt = None

        assert not reader.closed


def test_seek_entry_holds_busy_across_steps(archive: Path) -> None:
    '''Concurrent calls on an ArchiveReader during seek_entry MUST raise RuntimeError instead of interleaving.'''
    from threading import Event, Thread

    entered = Event()
    release = Event()
    armed = False

    class PausingSource(FailingSource):
        __slots__ = ()

        def read(self: Self, size: int = -1, /) -> bytes:
            nonlocal armed
            if armed:
                armed = False
                entered.set()
                release.wait(timeout=5)
            return super().read(size)

    source = PausingSource(archive.read_bytes())

    with ArchiveReader(source, formats=('zip',), block_size=0x400) as reader:
        armed = True
        seek_errors: list[BaseException] = []

        def seeker() -> None:
            try:
                reader.seek_entry('last.bin')
            except BaseException as exc:  # pragma: no cover
                seek_errors.append(exc)

        thread = Thread(target=seeker)
        thread.start()
        assert entered.wait(timeout=5)

        with pytest.raises(RuntimeError, match='already in use'):
            reader.seek_entry('first.bin')
        with pytest.raises(RuntimeError, match='already in use'):
            reader.next_entry()

        release.set()
        thread.join(timeout=5)
        assert seek_errors == []
        assert reader.entry is not None
        assert reader.entry.pathname == 'last.bin'


def test_reentrant_rewind(archive: Path) -> None:
    '''Using a reader from the source while it rewinds MUST raise instead of using the released libarchive state.'''
    class Reentrant(FailingSource):
        __slots__ = ('attempt',)

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.attempt: Callable[[], object] | None = None

        def seek(self: Self, offset: int, whence: int = 0, /) -> int:
            if self.attempt is not None and (offset, whence) == (0, 0):
                self.attempt()

            return super().seek(offset, whence)

    source = Reentrant(archive.read_bytes())

    with ArchiveReader(source, formats=('zip',)) as reader:
        for attempt in (reader.next_entry, reader.read, reader.rewind, reader.close):
            source.attempt = attempt

            with pytest.raises(RuntimeError, match='already in use'):
                reader.rewind()

            source.attempt = None

        assert not reader.closed
        reader.rewind()
        assert reader.next_entry() is not None


def test_failed_rewind(archive: Path) -> None:
    '''A reader whose rewind failed MUST raise when used until it is rewound successfully.'''
    class Unseekable(FailingSource):
        __slots__ = ()

        def seek(self: Self, offset: int, whence: int = 0, /) -> int:
            if self.fail_seek:
                raise LookupError('simulated seek failure')

            return super().seek(offset, whence)

    source = Unseekable(archive.read_bytes())

    with ArchiveReader(source, formats=('zip',)) as reader:
        source.fail_seek = True

        with pytest.raises(LookupError, match='simulated seek failure'):
            reader.rewind()

        for attempt in (reader.next_entry, reader.read):
            with pytest.raises(ValueError, match='could not be reopened'):
                attempt()

        source.fail_seek = False
        reader.rewind()
        assert reader.next_entry() is not None


def test_filter_and_symlink(tmp_path: Path) -> None:
    '''Filters MUST be applied when requested, and symbolic links MUST expose their target.'''
    path = tmp_path / 'links.tar.gz'

    with tarfile.open(path, mode='x:gz') as target:
        link = tarfile.TarInfo('link')
        link.type = tarfile.SYMTYPE
        link.linkname = 'target/of/link'
        link.mtime = 0x4000_0000
        target.addfile(link)
        regular = tarfile.TarInfo('regular')
        regular.size = 4
        target.addfile(regular, BytesIO(b'data'))

    assert not is_archive(path, formats=('tar',))
    assert is_archive(path, formats=('tar',), filters=('gzip',))

    with ArchiveReader(path, formats=('tar',), filters=('gzip',)) as reader:
        entry = reader.seek_entry('link')
        assert entry.is_symlink and not entry.is_file and not entry.is_dir
        assert entry.symlink_target == 'target/of/link'
        assert entry.mtime_ns == 0x4000_0000 * 1_000_000_000
        assert reader.read() == b''
        assert reader.seek_entry('regular').symlink_target is None
        assert reader.read() == b'data'


@pytest.mark.romtest
def test_seven_zip(native_test_data: Callable[[str], Path]) -> None:
    '''7-Zip archives MUST be readable.'''
    with ZipFile(native_test_data('case1.zip')) as reference:
        expected = reference.read('test.dat')

    with ArchiveReader(native_test_data('case1.7z'), formats=('7zip',)) as reader:
        assert tuple(e.pathname for e in reader) == ('test.dat',)
        reader.seek_entry('test.dat')
        assert reader.read() == expected


@pytest.mark.romtest
@pytest.mark.parametrize('name', ('iso9660-plain.iso', 'iso9660-joliet.iso'))
def test_iso9660_stream(name: str, native_test_data: Callable[[str], Path]) -> None:
    '''ISO 9660 filesystems MUST be readable from a stream, as needed to serve as a filesystem backend.'''
    source = BytesIO(native_test_data(name).read_bytes())

    with ArchiveReader(source, formats=('iso9660',)) as reader:
        entries = {e.pathname.lower().rstrip('.'): e for e in reader}
        assert entries['subdir'].is_dir
        hello = entries['subdir/hello.txt']
        assert hello.is_file
        assert hello.size == 28
        reader.seek_entry(hello)
        assert reader.read() == b'ISO filesystem test payload\n'


def run_in_subinterpreters(name: Literal['isolated', 'legacy'], code: str, shared: dict[str, object]) -> list[str | None]:
    '''Run code in two subinterpreters at the same time, and return the formatted exception each raised, if any.

       The subinterpreters use the named configuration, and check whether
       extension modules support them in either case.'''
    config = _interpreters.new_config(name, check_multi_interp_extensions=True)
    interpreters = [_interpreters.create(config) for _ in range(2)]
    failures: list[str | None] = [None] * len(interpreters)

    def run(index: int) -> None:
        failure = _interpreters.exec(interpreters[index], code, shared)
        failures[index] = None if failure is None else failure.formatted

    try:
        threads = [Thread(target=run, args=(index,)) for index in range(len(interpreters))]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()
    finally:
        for interpreter in interpreters:
            _interpreters.destroy(interpreter)

    return failures


# The number of new processes run_first_use() runs, and the script it runs in each of them.
FIRST_USE_PROCESSES: Final = 3
FIRST_USE_SCRIPT: Final = '''if True:
    import ast
    import ctypes
    import importlib.machinery
    import importlib.util
    import sys
    import threading
    import _interpreters

    module, code, shared = sys.argv[1], sys.argv[2], ast.literal_eval(sys.argv[3])

    # The extension is only mapped, without being executed, so that it is known to the ThreadSanitizer runtime of GCC,
    # which can only symbolize the modules that were mapped when it first symbolized anything.
    package = importlib.util.find_spec(module)
    name = module.rpartition('.')[2]
    ctypes.CDLL(importlib.machinery.PathFinder.find_spec(f'{module}._{name}', package.submodule_search_locations).origin)
    config = _interpreters.new_config('isolated', check_multi_interp_extensions=True)
    interpreters = [_interpreters.create(config) for _ in range(2)]
    barrier = threading.Barrier(len(interpreters))
    failures = []

    # The subinterpreters import the module at the same time, and then use it at the same time, so that
    # ThreadSanitizer also sees the first use, which the locks taken during the imports could order otherwise.
    def run(interpreter):
        for step in (f'import {module}', code):
            barrier.wait()
            failure = _interpreters.exec(interpreter, step, shared)
            if failure is not None:
                failures.append(failure.formatted)
                barrier.abort()
                return

    threads = [threading.Thread(target=run, args=(interpreter,)) for interpreter in interpreters]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for interpreter in interpreters:
        _interpreters.destroy(interpreter)

    sys.exit('\\n'.join(failures) or None)
'''


def run_first_use(code: str, shared: dict[str, object]) -> subprocess.CompletedProcess[str]:
    '''Run code in a new process, in two subinterpreters with a GIL of their own, after importing the module in both.

       The module is not used in the process before, so this exercises its
       first import and first use in the process, and the initialization of
       the libraries linked into it, from both of them in parallel.
       ThreadSanitizer, when preloaded, is inherited by the process, and
       makes it fail on races. As the order of the threads can still hide a
       race from it, several processes are run, until one of them fails.'''
    command = (sys.executable, '-I', '-c', FIRST_USE_SCRIPT, 'frit.native.archive', code, repr(shared))

    for _ in range(FIRST_USE_PROCESSES):
        result = subprocess.run(command, capture_output=True, text=True, check=False)

        if result.returncode != 0:
            break

    return result


@pytest.mark.parametrize('name', ('isolated', 'legacy'))
def test_subinterpreters(name: Literal['isolated', 'legacy'], archive: Path) -> None:
    '''The module MUST work in several subinterpreters at the same time, with a GIL of their own or not, from any of their threads.'''
    with ArchiveReader(archive) as reader:
        expected = tuple((entry.pathname, reader.read()) for entry in reader)

    code = '''if True:
        from io import BytesIO
        from threading import Thread
        from frit.native.archive import ArchiveReader

        def members(source):
            with ArchiveReader(source) as reader:
                return tuple((entry.pathname, reader.read()) for entry in reader)

        results = []
        thread = Thread(target=lambda: results.append(members(BytesIO(open(path, 'rb').read()))))
        thread.start()
        thread.join()
        assert results == [members(path)] == [expected]
    '''

    assert run_in_subinterpreters(name, code, {'path': str(archive), 'expected': expected}) == [None, None]

def test_subinterpreter_builtins(archive: Path) -> None:
    '''Builtins MUST be those of the interpreter using the module, not those of the last interpreter importing it.'''
    code = '''if True:
        import builtins
        builtins.open = builtins.id = len
        import frit.native.archive._archive
    '''

    assert run_in_subinterpreters('legacy', code, {}) == [None, None]

    with ArchiveReader(archive) as reader:
        assert reader.next_entry() is not None


def test_first_use_in_subinterpreters(archive: Path) -> None:
    '''The module MUST work when its first use in the process is by several subinterpreters with a GIL of their own at once.'''
    # Digests of the members keep the arguments of the new process short.
    with ArchiveReader(archive) as reader:
        expected = tuple((entry.pathname, sha256(reader.read()).hexdigest()) for entry in reader)

    code = '''if True:
        from hashlib import sha256
        from frit.native.archive import ArchiveReader

        with ArchiveReader(path) as reader:
            assert tuple((entry.pathname, sha256(reader.read()).hexdigest()) for entry in reader) == expected
    '''

    result = run_first_use(code, {'path': str(archive), 'expected': expected})

    assert result.returncode == 0, result.stderr
