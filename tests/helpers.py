# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Helpers shared between test modules.'''

from contextlib import closing, contextmanager
from io import BytesIO
from threading import Lock
from types import SimpleNamespace
from typing import TYPE_CHECKING, Final, cast
lazy import json
lazy import os
lazy import sqlite3

lazy from importlib import import_module
lazy from pathlib import Path
lazy from struct import pack
lazy from tempfile import TemporaryDirectory
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.formats import FRIT_PLUGINS
lazy from frit.core.plugin import PluginKind, PluginManager
lazy from frit.core.registry import FORMAT_REGISTRY, ROMAutodetectionRegistry
lazy from frit.core.rom.hash import hash_data
lazy from frit.core.util import ReflinkUnsupported, path_fingerprint, reflink_file, stream_lock

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable, Iterator, Mapping
    from types import ModuleType
    from typing import Any, BinaryIO, Self

    from frit.core.dat.plugin import DatabasePlugin
    from frit.core.rom.base import ROM, ROMView


#: The coarsest timestamp resolution of common local file systems, that of FAT, in nanoseconds.
TIMESTAMP_RESOLUTION_NS: Final = 2_000_000_000

def wait_for_stable_fingerprint(path: Path, interval: float = 0.05, timeout: float = 5.0) -> None:
    '''Wait until the fingerprint of `path` stays the same for `interval` seconds.

       On Windows, a deleted file that another program still has open,
       such as a virus scanner checking a newly written file, is only
       removed once that program closes it, and its directory's
       modification time can change then, after the deletion returned.'''
    import time

    deadline = time.monotonic() + timeout
    previous = path_fingerprint(path)
    while True:
        time.sleep(interval)
        current = path_fingerprint(path)
        if current == previous:
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f'The fingerprint of {path} did not settle')
        previous = current


def wait_for_new_timestamp(path: Path, timeout: float = 5.0) -> None:
    '''Wait until changes made from now on give files later modification times than that of `path`.

       File systems take modification times from a clock that may only
       advance every few milliseconds, as on Windows, so changes made in
       quick succession can leave a path's modification time, and so its
       fingerprint, unchanged. This waits until a probe file outside the
       directory of `path` gets a later modification time.

       The probe is created in the temporary directory, so that it cannot
       change the modification time of `path` or any of its ancestors. If
       that is on another file system than `path`, whose timestamps may be
       coarser, this also waits until the clock is more than
       TIMESTAMP_RESOLUTION_NS past the modification time of `path`, the
       coarsest resolution of common local file systems. File systems that
       take timestamps from the clock of another machine, such as network
       file systems, are not supported.'''
    import tempfile
    import time

    st = os.stat(path)
    reference = st.st_mtime_ns
    deadline = time.monotonic() + timeout

    with tempfile.TemporaryDirectory() as directory:
        if os.stat(directory).st_dev != st.st_dev:
            while time.time_ns() <= reference + TIMESTAMP_RESOLUTION_NS:
                if time.monotonic() > deadline:
                    raise TimeoutError(f'The clock did not advance past the modification time of {path}')
                time.sleep(0.01)

        probe = os.path.join(directory, 'probe')
        while True:
            with open(probe, 'wb'):
                pass
            if os.stat(probe).st_mtime_ns > reference:
                return
            if time.monotonic() > deadline:
                raise TimeoutError(f'The modification time of {path} did not advance')
            time.sleep(0.001)


def make_sparse(file: BinaryIO) -> None:
    '''Mark an open file as sparse, so that seeking past its end and writing does not allocate the skipped space.

       Files are sparse by default elsewhere, but not on Windows, where the
       file is marked sparse with FSCTL_SET_SPARSE.'''
    if os.name != 'nt':
        return

    import ctypes
    import msvcrt

    returned = ctypes.c_uint32()
    kernel32 = getattr(ctypes, 'WinDLL')('kernel32', use_last_error=True)
    handle = getattr(msvcrt, 'get_osfhandle')(file.fileno())
    if not kernel32.DeviceIoControl(
        ctypes.c_void_p(handle), 0x000900C4, None, 0, None, 0, ctypes.byref(returned), None,
    ):
        raise OSError(None, 'Could not make the file sparse', file.name, getattr(ctypes, 'get_last_error')())


class FetchGeneration:
    '''Compares equal to any generation directory of fetched files under `root`, the `fetch_path` of a plugin.'''
    __slots__ = ('root',)

    def __init__(self: Self, root: Path) -> None:
        self.root = root

    def __eq__(self: Self, other: object) -> bool:
        from pathlib import Path

        return isinstance(other, Path) and other.parent == self.root and len(other.name) == 32 and all(
            c in '0123456789abcdef' for c in other.name)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self: Self) -> str:
        return f'<a fetch generation in {self.root}>'


def fetched_files_path(plugin: DatabasePlugin[Any]) -> Path:
    '''Return the directory holding the fetched files of `plugin` that readers use.

       For plugins that give `staged_fetch=True`, an empty generation is
       published if there is none, so that tests can write files into it as
       a fetch would have.'''
    import json
    import uuid

    from frit.core.dat.plugin import MANIFEST

    if (path := plugin._published_fetch_path()) is not None:
        return path

    generation = uuid.uuid4().hex
    path = plugin.fetch_path / generation
    path.mkdir(parents=True)
    (plugin.fetch_path / MANIFEST).write_text(json.dumps({'version': 1, 'generation': generation}))
    return path


def query_dat_index(cache: Path, statement: str, /, *parameters: object) -> list[tuple[Any, ...]]:
    '''Run an SQL statement on the index of the DAT disk cache in `cache`, and return the rows of its result.'''
    from frit.core.dat.diskcache import INDEX_FILE

    path = cache / INDEX_FILE
    assert path.is_file()

    with closing(sqlite3.connect(path)) as db, db:
        return db.execute(statement, parameters).fetchall()


def read_dat_index(cache: Path, /) -> list[dict[str, Any]]:
    '''Return the entries of the index of the DAT disk cache in `cache`, in the order they were added.'''
    columns = ('path', 'format', 'mark', 'directory', 'source_mtime', 'format_revision', 'dependencies')
    rows = [
        dict(zip(columns, row, strict=True)) for row in query_dat_index(cache, f'SELECT {", ".join(columns)} FROM entry ORDER BY id')
    ]

    for row in rows:
        row['path'] = row['path'].decode('utf-8', 'surrogatepass')
        row['dependencies'] = json.loads(row['dependencies'])

    return rows


# What prevents tests from using a feature, or None, by the device of the directory that they use and the name of the feature.
_FILESYSTEM_PROBLEMS: Final[dict[tuple[int, str], str | None]] = {}
_FILESYSTEM_LOCK: Final = Lock()


def _require(directory: Path, feature: str, probe: Callable[[str], str | None]) -> None:
    '''Skip the calling test if `probe` finds that the filesystem of the existing directory `directory` lacks a feature.

       `probe` gets an empty directory on that filesystem. It returns what
       is wrong or raises OSError if the feature is missing. Each filesystem
       is only checked once for each feature.'''
    key = (os.stat(directory).st_dev, feature)
    with _FILESYSTEM_LOCK:
        if key not in _FILESYSTEM_PROBLEMS:
            with TemporaryDirectory(dir=directory, ignore_cleanup_errors=True) as temp:
                try:
                    _FILESYSTEM_PROBLEMS[key] = probe(temp)
                except OSError as exc:
                    _FILESYSTEM_PROBLEMS[key] = str(exc)
        problem = _FILESYSTEM_PROBLEMS[key]

    if problem is not None:
        pytest.skip(f'{feature} not supported here: {problem}')


def _write_probe(directory: str, name: str = 'probe') -> str:
    '''Create a file with some data in `directory` and return its path.'''
    path = os.path.join(directory, name)
    with open(path, 'wb') as stream:
        stream.write(b'data')
    return path


def require_symlinks(directory: Path, *, follow: bool = True) -> None:
    '''Skip the calling test if this process cannot create and follow symbolic links on the filesystem of `directory`.

       Some filesystems, such as FAT and exFAT, do not support them. On
       Windows, unprivileged users can only create them in Developer Mode,
       and processes with Redirection Guard enforced, such as those started
       by the OpenSSH server, do not follow those that unprivileged users
       created. Set `follow` to False if the test only needs links to exist.

       Like the other functions for features of filesystems, call this with
       an existing directory that the test uses, such as `tmp_path`, before
       using the feature.'''
    def probe(temp: str) -> None:
        target = os.path.join(temp, 'directory')
        os.mkdir(target)
        file = _write_probe(target)
        os.symlink(file, os.path.join(temp, 'file-link'))
        os.symlink(target, os.path.join(temp, 'directory-link'), target_is_directory=True)

        for path in (os.path.join(temp, 'file-link'), os.path.join(temp, 'directory-link', 'probe')) if follow else ():
            with open(path, 'rb') as stream:
                stream.read()

    _require(directory, 'following symbolic links is' if follow else 'creating symbolic links is', probe)


def require_hard_links(directory: Path) -> None:
    '''Skip the calling test if the filesystem of `directory` does not support hard links.'''
    def probe(temp: str) -> str | None:
        file, link = _write_probe(temp), os.path.join(temp, 'link')
        os.link(file, link)
        return None if os.path.samefile(file, link) else 'links are separate files'

    _require(directory, 'hard links are', probe)


def require_named_pipes(directory: Path) -> None:
    '''Skip the calling test if the system, or the filesystem of `directory`, does not support named pipes.'''
    def probe(temp: str) -> str | None:
        make_pipe = getattr(os, 'mkfifo', None)
        if make_pipe is None:
            return 'the system has none'
        make_pipe(os.path.join(temp, 'pipe'))
        return None

    _require(directory, 'named pipes are', probe)


def require_permissions(directory: Path) -> None:
    '''Skip the calling test if the filesystem of `directory` does not keep the POSIX permissions of files, as on Windows.'''
    def probe(temp: str) -> str | None:
        path = _write_probe(temp)
        for mode in (0o600, 0o644, 0o755, 0o444):
            os.chmod(path, mode)
            if (found := os.stat(path).st_mode & 0o777) != mode:
                return f'a file has mode {found:o} instead of {mode:o}'
        return None

    _require(directory, 'POSIX permissions are', probe)


def require_executables(directory: Path) -> None:
    '''Skip the calling test if permissions do not decide which files on the filesystem of `directory` are executable.

       This does not skip tests on Windows, where every file counts as
       executable.'''
    def probe(temp: str) -> str | None:
        path = _write_probe(temp)
        os.chmod(path, 0o755)
        if not os.access(path, os.X_OK):
            return 'files cannot be made executable'
        os.chmod(path, 0o644)
        return 'every file is executable' if os.name != 'nt' and os.access(path, os.X_OK) else None

    _require(directory, 'executable files are', probe)


def require_sparse_files(directory: Path) -> None:
    '''Skip the calling test if skipped space in files takes up space on the filesystem of `directory`.

       Tests MUST still call make_sparse() for the files that they create.'''
    def probe(temp: str) -> str | None:
        size = 64 << 20
        with open(os.path.join(temp, 'probe'), 'wb') as stream:
            make_sparse(stream)
            stream.seek(size)
            stream.write(b'data')
            stream.flush()
            os.fsync(stream.fileno())
            # Windows does not report this, but make_sparse() fails there if sparse files are not supported.
            blocks = getattr(os.fstat(stream.fileno()), 'st_blocks', 0)
        return f'{blocks * 512} bytes are used for 4 bytes of data' if blocks * 512 >= size else None

    _require(directory, 'sparse files are', probe)


def require_reflinks(directory: Path) -> None:
    '''Skip the calling test if the filesystem of `directory` does not support reflinks.

       Other errors of reflink_file() are not a reason to skip tests of it.'''
    def probe(temp: str) -> str | None:
        source, target = Path(_write_probe(temp)), Path(temp, 'reflink')
        try:
            reflink_file(source, target)
        except ReflinkUnsupported as exc:
            return str(exc)
        except OSError as exc:
            raise RuntimeError('Could not check for reflinks') from exc
        return None

    _require(directory, 'reflinks are', probe)


def require_file_name(directory: Path, name: str) -> None:
    '''Skip the calling test if files on the filesystem of `directory` cannot have the name `name`.'''
    def probe(temp: str) -> str | None:
        _write_probe(temp, name)
        found = os.listdir(temp)
        return None if found == [name] else f'the file is named {found}'

    _require(directory, f'the file name {name!r} is', probe)


def native_available(name: str) -> bool:
    '''Return whether the frit.native package `name`, such as `lhasa`, can be imported.'''
    try:
        import_module(f'frit.native.{name}')
    except ImportError:
        return False

    return True


def requires_native(name: str) -> pytest.MarkDecorator:
    '''Mark a test that exercises the frit.native package `name` itself to be skipped when it is not installed.

       Tests of the behavior without the package MUST NOT use this, and MUST make it unavailable instead.'''
    return pytest.mark.skipif(not native_available(name), reason=f'frit.native.{name} is not installed')



def load_seven_zip_fallback() -> ModuleType:
    '''Load a private copy of the container module with the native backend unavailable.'''
    import sys

    from importlib.util import module_from_spec, spec_from_file_location

    from frit.core.file.container import seven_zip

    name = 'frit.core.file.container._seven_zip_test'
    assert seven_zip.__file__ is not None
    spec = spec_from_file_location(name, seven_zip.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, 'frit.native.seven_zip', None)
        patch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
    return module


#: Stand-in for the metadata of a ROM without a separate derived libretro ID or rules for trimming.
UNDERIVED_META: Final = SimpleNamespace(libretro_derived_id=None, lr_crc=None, trimming=None)


class ViewHashes(dict[str, str]):
    '''Stand-in for the Hashes of a ROM that has the given identifiers, and hashes its views each time.'''
    __slots__ = ()

    def match_digests(self: Self, view: ROMView, names: tuple[str, ...]) -> frozendict[str, str]:
        return hash_data(view.data, names)


class _RecordedIdentifiers(ViewHashes):
    '''The hashes of an IdentifierROM.'''
    __slots__ = ('computed',)

    def __init__(self: Self, identifiers: dict[str, str]) -> None:
        super().__init__(identifiers)
        self.computed: list[str] = []

    def __getitem__(self: Self, name: str) -> str:
        self.computed.append(name)
        return super().__getitem__(name)


class IdentifierROM:
    '''Stand-in for a ROM whose derived libretro ID is separate from its libretro ID.

       `computed` lists the libretro IDs that were looked up, in order.'''
    __slots__ = ('hashes', 'libretro_derived_id_first', 'match_views', 'path', 'serial')

    META: Final = SimpleNamespace(libretro_derived_id=ViewHashes, lr_crc=None)
    match_unreproducible: Final[frozenset[str]] = frozenset()

    def __init__(
        self: Self, libretro_id: str, derived_id: str, *, derived_first: bool, path: Path, views: tuple[ROMView, ...] = (),
        serial: str | None = None,
    ) -> None:
        self.hashes = _RecordedIdentifiers({
            'retroachievements_hash': 'Not Supported', 'libretro_crc': libretro_id, 'libretro_derived_id': derived_id,
        })
        self.libretro_derived_id_first = derived_first
        self.match_views = views
        self.path = path
        self.serial = serial

    @property
    def computed(self: Self) -> list[str]:
        return [name for name in self.hashes.computed if name != 'retroachievements_hash']


class ShortStream(BytesIO):
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return super().read(1 if size is None or size < 0 else min(size, 1))

    def write(self: Self, data: Buffer, /) -> int:
        return super().write(bytes(data)[:1])


class SequentialWriteStream(BytesIO):
    '''A stream that raises AssertionError if it is read, or written anywhere other than at its end.

       It shows that output is written in a single pass. Seeking is allowed, so that the size of the stream can be found
       and its position reset once the output is written.'''
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        raise AssertionError('Output stream read while it was being written')

    def write(self: Self, data: Buffer, /) -> int:
        assert self.tell() == len(self.getbuffer()), 'Output stream written other than at its end'
        return super().write(data)


def assert_stream_lock_held(stream: object) -> None:
    '''Raise AssertionError if the calling thread does not hold the frit.core.util.stream_lock() of `stream`.'''
    assert getattr(stream_lock(stream), '_is_owned')(), 'Shared stream used without holding its stream_lock()'


class LockCheckedStream(BytesIO):
    '''A stream that raises AssertionError if it is read, or positioned other than relative to its end, without holding
       the lock that frit.core.util.stream_lock() returns for it.

       Seeking relative to the end is allowed, as it is used to find the size of a stream, and does not affect reads made
       while holding the lock.'''
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        assert_stream_lock_held(self)
        return super().read(size)

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        if whence != 2:
            assert_stream_lock_held(self)

        return super().seek(offset, whence)


def ambiguous_archive(get_test_data: Callable[[str], Path], directory: Path) -> Path:
    '''Create a ZIP archive holding two homebrew ROMs, so that its members match different formats.'''
    path = directory / 'roms.zip'

    with ZipFile(path, 'w') as archive:
        for name in ('240pee.nes', 'gb240p.gb'):
            archive.write(get_test_data(name), name)

    return path


def undetectable_archive(directory: Path) -> Path:
    '''Create a ZIP archive holding two CUE sheets, so that no multi-file format can tell which one to check.'''
    path = directory / 'discs.zip'

    with ZipFile(path, 'w') as archive:
        for name in ('a', 'b'):
            archive.writestr(f'{name}.cue', f'FILE "{name}.bin" BINARY\n')

    return path


# The logo that the boot ROM compares against 0x0104-0x0133, from Pan Docs, The Cartridge Header.
# https://gbdev.io/pandocs/The_Cartridge_Header.html
_GB_LOGO: Final = bytes.fromhex(
    'ceed6666cc0d000b03730083000c000d0008111f8889000edccc6ee6ddddd999bbbb67636e0eecccdddc999fbbb9333e'  # pragma: allowlist secret
)

# The strings referenced by the SDSC header of the synthetic Master System ROM.
SYNTHETIC_SMS_AUTHOR: Final = 'FRIT Test Author'
SYNTHETIC_SMS_NAME: Final = 'FRIT Test ROM'
SYNTHETIC_SMS_DESCRIPTION: Final = 'Synthetic ROM\nfor testing'


@contextmanager
def private_rom_plugin(
    monkeypatch: pytest.MonkeyPatch, plugin_id: str, config: Mapping[str, object] | None = None,
) -> Iterator[PluginManager]:
    '''Load the built-in ROM plugin `plugin_id` into a private plugin manager and format registry, and make it the active manager.

       The plugin is loaded with `config` if it is given, and is otherwise left to be loaded on demand. The private
       manager keeps the plugin configuration and registrations isolated from other tests.'''
    manager = PluginManager()
    registry = ROMAutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=manager)
    monkeypatch.setattr(FRIT_PLUGINS[plugin_id], 'REGISTRY', lambda: registry)
    manager.load_plugin_module('frit.core.formats', exclude=tuple(pid for pid in FRIT_PLUGINS if pid != plugin_id))
    try:
        with manager.activate():
            if config is not None:
                manager.reload_plugin('frit.core.formats', plugin_id, config)
            yield manager
    finally:
        manager.shutdown()


def _filler(size: int) -> bytearray:
    '''Return non-uniform filler data, so that reordered or shifted bytes are detectable.'''
    return bytearray(index * 7 % 251 for index in range(size))


def write_dreamcast_sheet(chd: Path, directory: Path, name: str = 'disc') -> dict[str, bytes]:
    '''Convert a Dreamcast CHD to a CUE sheet with tracks in an existing directory, and return the files by name.

       The tracks are called `.trk`, as many raw formats match any file called `.bin`, which makes a scan slow.'''
    load = cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])
    sheet = directory / f'{name}.cue'
    cast('type[ROM]', FORMAT_REGISTRY['sega-dreamcast-cue']).convert(load(chd), sheet)
    sheet.write_bytes(sheet.read_bytes().replace(b'.bin', b'.trk'))
    for track in directory.glob(f'{name} (Track *).bin'):
        track.rename(track.with_suffix('.trk'))
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir()) if path.stem.startswith(name)}


def synthetic_n64_rom(serial: bytes = b'AB', *, swapped: bool = False) -> bytes:
    '''Build a 1 MiB Nintendo 64 cartridge image in native byte order, or byte-swapped, with the given two-letter serial.'''
    data = bytearray(0x100000)
    data[:0x4] = bytes.fromhex('80371240')
    data[0x7] = 0x0f
    data[0x20:0x34] = b'SYNTHETIC N64'.ljust(20, b' ')
    data[0x3b:0x3f] = b'N' + serial + b'E'

    if swapped:
        data[::2], data[1::2] = data[1::2], data[::2]

    return bytes(data)


def synthetic_gba_rom(size: int) -> bytes:
    '''Build a Game Boy Advance ROM of the given size that only has a valid header, as described in GBATEK, GBA Cartridge Header.'''
    data = bytearray(size)
    data[0x04:0xa0] = NINTENDO_LOGO
    data[0xa0:0xb2] = b'FRIT TEST\0\0\0ATEE00'
    data[0xb2] = 0x96
    data[0xbd] = -(sum(data[0xa0:0xbd]) + 0x19) & 0xff
    return bytes(data)


def synthetic_cci(media_size: int) -> bytes:
    '''Build the used data of a Nintendo 3DS cartridge image, whose header states the given size in bytes for the full dump.

       The layout follows 3DBrew, NCSD. The image has one partition, which only has a magic number, its size, and varied data.'''
    data = bytearray(0x40200)
    data[0x100:0x108] = b'NCSD' + (media_size // 0x200).to_bytes(4, 'little')
    data[0x120:0x128] = (0x20).to_bytes(4, 'little') + (0x1e1).to_bytes(4, 'little')
    data[0x18d] = 1
    data[0x4100:0x4108] = b'NCCH' + (0x1e1).to_bytes(4, 'little')
    data[0x3ff00:0x40100] = bytes(range(256)) * 2
    return bytes(data)


def synthetic_gb_rom(cgb_flag: int) -> bytes:
    '''Build a 32 KiB Game Boy ROM with the given CGB flag and valid checksums.

       The layout follows Pan Docs, The Cartridge Header.'''
    data = _filler(0x8000)
    data[0x100:0x104] = b'\x00\xc3\x50\x01'  # Entry point: nop, then jp 0x0150.
    data[0x104:0x134] = _GB_LOGO
    data[0x134:0x143] = b'FRIT TEST'.ljust(0xf, b'\0')  # Title, with a zeroed manufacturer code.
    data[0x143] = cgb_flag
    data[0x144:0x14d] = bytes(9)  # No licensee, SGB support, mapper, or RAM, and a 32 KiB ROM.
    data[0x14d] = -sum(value + 1 for value in data[0x134:0x14d]) & 0xff
    data[0x14e:0x150] = bytes(2)
    data[0x14e:0x150] = (sum(data) & 0xffff).to_bytes(2, 'big')
    return bytes(data)


def synthetic_sms_rom() -> bytes:
    '''Build a 32 KiB Sega Master System ROM with an SDSC header and a valid checksum.

       The layout follows https://www.smspower.org/Development/ROMHeader and
       https://www.smspower.org/Development/SDSCHeader.'''
    data = _filler(0x8000)
    strings = (SYNTHETIC_SMS_AUTHOR, SYNTHETIC_SMS_NAME, SYNTHETIC_SMS_DESCRIPTION)
    pointers = []
    offset = 0x7f00

    for string in strings:
        encoded = string.encode('utf8') + b'\0'
        data[offset:offset + len(encoded)] = encoded
        pointers.append(offset.to_bytes(2, 'little'))
        offset += len(encoded)

    # Version 1.05, built on 2026-11-10, with the date stored as day, month, and little-endian year in BCD.
    data[0x7fe0:0x7ff0] = b'SDSC\x01\x05\x10\x11\x26\x20' + b''.join(pointers)
    # Product code 11234, version 0, region 4 (SMS export), and size code 0xc (32 KiB).
    data[0x7ff0:0x8000] = b'TMR SEGA' + bytes(4) + b'\x34\x12\x10\x4c'
    data[0x7ffa:0x7ffc] = (sum(data[:0x7ff0]) & 0xffff).to_bytes(2, 'little')
    return bytes(data)


# The Nintendo logo shared by Game Boy Advance and Nintendo DS cartridge headers, from GBATEK, GBA Cartridge Header.
# https://problemkaputt.de/gbatek-gba-cartridge-header.htm
NINTENDO_LOGO: Final = bytes.fromhex(
    '24ffae51699aa2213d84820a84e409ad11248b98c0817f21a352be199309ce2010464a4af82731ec58c7e833'  # pragma: allowlist secret
    '82e3cebf85f4df94ce4b09c194568ac01372a7fc9f844d73a3ca9a615897a327fc039876231dc7610304ae56'  # pragma: allowlist secret
    'bf38840040a70efdff52fe036f9530f197fbc08560d68025a963be03014e38e2f9a234ffbb3e0344780090cb'  # pragma: allowlist secret
    '88113a9465c07c6387f03cafd625e48b380aac7221d4f807'  # pragma: allowlist secret
)

# Synthetic Nintendo DS ROM layout: binary and icon/title locations and sizes, and the total ROM size.
SYNTHETIC_NDS_ARM9: Final = (0x4000, 0x1000)
SYNTHETIC_NDS_ARM7: Final = (0x8000, 0x800)
SYNTHETIC_NDS_ICON: Final = 0xc000
SYNTHETIC_NDS_SIZE: Final = 0x2_0000


def gbatek_crc16(data: bytes, crc: int = 0xffff) -> int:
    '''Compute a CRC-16 as given by the pseudo code for the GetCRC16 BIOS function in GBATEK, BIOS Misc Functions.

       https://problemkaputt.de/gbatek-bios-misc-functions.htm'''
    val = (0xc0c1, 0xc181, 0xc301, 0xc601, 0xcc01, 0xd801, 0xf001, 0xa001)

    for byte in data:
        crc ^= byte

        for j in range(8):
            carry = crc & 1
            crc >>= 1

            if carry:
                crc ^= val[j] << (7 - j)

    return crc


def synthetic_nds_rom(unit_code: int, game_code: bytes, file_type: int | None = None) -> bytes:
    '''Build a 128 KiB decrypted Nintendo DS or DSi ROM with valid checksums.

       The layout follows GBATEK, DS Cartridge Header and DSi Cartridge Header. When `file_type` is
       given, a DSi extended header is included with that title ID file type.

       https://problemkaputt.de/gbatek-ds-cartridge-header.htm
       https://problemkaputt.de/gbatek-dsi-cartridge-header.htm'''
    data = _filler(SYNTHETIC_NDS_SIZE)
    data[:0x4000] = bytes(0x4000)
    data[0x000:0x00c] = b'FRIT TEST'.ljust(12, b'\0')
    data[0x00c:0x010] = game_code
    data[0x010:0x012] = b'00'
    data[0x012] = unit_code
    data[0x014] = 0  # 128 KiB device capacity.

    for base, (offset, size), ram in ((0x20, SYNTHETIC_NDS_ARM9, 0x0200_0000), (0x30, SYNTHETIC_NDS_ARM7, 0x0238_0000)):
        data[base:base + 0x10] = b''.join(x.to_bytes(4, 'little') for x in (offset, ram, ram, size))

    data[0x068:0x06c] = SYNTHETIC_NDS_ICON.to_bytes(4, 'little')
    data[0x080:0x084] = (SYNTHETIC_NDS_ICON + 0xa00).to_bytes(4, 'little')
    data[0x084:0x088] = (0x4000).to_bytes(4, 'little')
    data[0x0c0:0x15c] = NINTENDO_LOGO
    data[0x15c:0x15e] = (0xcf56).to_bytes(2, 'little')

    if file_type is not None:
        data[0x1b0:0x1b4] = (0xffff_ffff).to_bytes(4, 'little')  # Region free.
        data[0x1bf] = 0x01
        data[0x210:0x214] = (SYNTHETIC_NDS_ICON + 0xa00).to_bytes(4, 'little')
        data[0x230:0x234] = game_code[::-1]
        data[0x234:0x238] = bytes((file_type, 0x00, 0x03, 0x00))

    data[0x15e:0x160] = gbatek_crc16(bytes(data[:0x15e])).to_bytes(2, 'little')
    return bytes(data)


def canonical_files(rom: ROM) -> dict[str, bytes] | None:
    '''Map what follows the name of a ROM in the names of its canonical files to their data, or return None if it has no canonical data.'''
    if (canonical := rom.canonical_data) is None:
        return None

    files = {}
    for file in canonical.files:
        assert file.view in rom.match_views
        file.view.data.seek(0)
        files[file.ending] = file.view.data.read()
    return files


def synthetic_supercard_header() -> bytes:
    '''Build a 512-byte SuperCard header.

       Only the values that rcheevos checks to detect the header in rc_hash_nintendo_ds() are set, the rest is filler.
       https://github.com/RetroAchievements/rcheevos/blob/develop/src/hash/rc_hash_rom.c'''
    data = _filler(0x200)
    data[0x00:0x04] = b'\x2e\x00\x00\xea'
    data[0xb0:0xb4] = b'\x44\x46\x96\x00'
    return bytes(data)


def _dos_header(new_header: bool) -> bytearray:
    '''Build a 512-byte DOS MZ executable whose header spans 64 bytes.

       With `new_header`, the relocation table offset and the new executable header offset are both 0x40.'''
    data = bytearray(0x200)
    # e_magic, e_cblp, e_cp, e_crlc, e_cparhdr, e_minalloc, e_maxalloc, e_ss, e_sp, e_csum, e_ip, e_cs, e_lfarlc
    data[:0x1A] = pack('<2s12H', b'MZ', 0, 1, 0, 4, 0, 0xFFFF, 0, 0xB8, 0, 0, 0, 0x40 if new_header else 0x1C)
    data[0x3C:0x40] = pack('<I', 0x40 if new_header else 0)
    return data


def executable_stub(kind: str = 'pe') -> bytes:
    '''Build the executable header of a self-extracting archive stub of the given `kind`.

       The kinds are `dos` (a DOS MZ executable), `pe` and `pe64` (PE32 and
       PE32+ images), `ne` (a 16-bit Windows executable), `elf32` (a
       big-endian ELF32 executable), `elf64` (a little-endian ELF64 shared
       object), `macho` (a 64-bit Mach-O executable), and `fat` (a universal
       binary holding it). Only the headers are valid; the code is filler.

       The layouts follow the DOS EXE header in Ralf Brown's Interrupt List
       (INT 21/AH=4Bh), the Microsoft PE Format specification, the System V
       ABI for ELF, and Apple's <mach-o/loader.h> and <mach-o/fat.h>.
       https://learn.microsoft.com/en-us/windows/win32/debug/pe-format
       https://refspecs.linuxfoundation.org/elf/gabi4+/ch4.eheader.html
       https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h'''
    match kind:
        case 'dos':
            return bytes(_dos_header(False))
        case 'pe' | 'pe64':
            data = _dos_header(True)
            wide = kind == 'pe64'
            optional = bytearray(0xF0 if wide else 0xE0)
            optional[:2] = pack('<H', 0x20B if wide else 0x10B)
            # Signature, Machine, NumberOfSections, TimeDateStamp, PointerToSymbolTable, NumberOfSymbols,
            # SizeOfOptionalHeader, Characteristics
            coff = pack('<4sHHIIIHH', b'PE\0\0', 0x8664 if wide else 0x14C, 1, 0, 0, 0, len(optional), 0x0102)
            # Name, VirtualSize, VirtualAddress, SizeOfRawData, PointerToRawData
            section = pack('<8sIIII16x', b'.text', 0x200, 0x1000, 0x200, 0x200)
            header = coff + optional + section
            data[0x40:0x40 + len(header)] = header
            return bytes(data) + bytes(0x200)
        case 'ne':
            data = _dos_header(True)
            data[0x40:0x42] = b'NE'
            return bytes(data)
        case 'elf32':
            # e_ident, then e_type, e_machine, e_version, e_entry, e_phoff, e_shoff, e_flags, e_ehsize, e_phentsize,
            # e_phnum, e_shentsize, e_shnum, e_shstrndx
            header = b'\x7fELF\x01\x02\x01' + bytes(9) + pack('>HHIIIIIHHHHHH', 2, 8, 1, 0, 0x34, 0, 0, 0x34, 0x20, 1, 0, 0, 0)
            return header + bytes(0x20)
        case 'elf64':
            header = b'\x7fELF\x02\x01\x01' + bytes(9) + pack('<HHIQQQIHHHHHH', 3, 0x3E, 1, 0, 0x40, 0, 0, 0x40, 0x38, 1, 0, 0, 0)
            return header + bytes(0x38)
        case 'macho':
            # magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved, then one 16-byte load command.
            return pack('<IiiIIIII', 0xFEEDFACF, 0x0100_0007, 3, 2, 1, 0x10, 0, 0) + pack('<II', 0x19, 0x10) + bytes(8)
        case 'fat':
            thin = executable_stub('macho')
            # magic, nfat_arch, then cputype, cpusubtype, offset, size, align of each fat_arch.
            return pack('>II', 0xCAFEBABE, 1) + pack('>iiIII', 0x0100_0007, 3, 0x1C, len(thin), 0) + thin
        case _:
            raise ValueError(kind)


# Synthetic ROMs available through the `get_test_data` fixture, for formats with no bundled homebrew ROM.
SYNTHETIC_ROMS: Final = frozendict({
    'synthetic-dmg.gb': lambda: synthetic_gb_rom(0x00),
    'synthetic-cgb.gbc': lambda: synthetic_gb_rom(0xc0),
    'synthetic.sms': synthetic_sms_rom,
    'synthetic-ds.nds': lambda: synthetic_nds_rom(0x00, b'AFRE'),
    'synthetic-dsi.nds': lambda: synthetic_nds_rom(0x03, b'DFRJ', 0x00),
    'synthetic-dsiware.nds': lambda: synthetic_nds_rom(0x03, b'KFRE', 0x04),
    'synthetic-dsiware-nds-mode.nds': lambda: synthetic_nds_rom(0x00, b'HFRE', 0x04),
    'synthetic-ds-supercard.nds': lambda: synthetic_supercard_header() + synthetic_nds_rom(0x00, b'AFRE'),
    'synthetic-dsi-supercard.nds': lambda: synthetic_supercard_header() + synthetic_nds_rom(0x03, b'DFRJ', 0x00),
    'synthetic-dsiware-supercard.nds': lambda: synthetic_supercard_header() + synthetic_nds_rom(0x03, b'KFRE', 0x04),
})
