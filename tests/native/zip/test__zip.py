# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.native.zip._zip.

   Raw deflate streams are decoded with the zlib module of the standard
   library, and zstd frames with its compression.zstd module. The output
   of zlib 1.1.3 is also compared with that of the zlib module when that
   uses zlib itself, as later releases reproduce it at the default
   compression level used for TorrentZip archives.'''

import random

from typing import TYPE_CHECKING, cast
lazy import _interpreters
lazy import subprocess
lazy import sys
lazy import sysconfig
lazy import zlib

lazy from compression import zstd
lazy from threading import Barrier, Thread

import pytest

from frit.native.zip import ZLIB_VERSION, ZSTD_VERSION, CompressionError, DeflateCompressor, ZstdCompressor

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Literal

# Data that is partly incompressible and partly highly compressible, and larger than the default zstd job size at level 19.
DATA: Final = random.Random(0).randbytes(0x30_0000) + b'compressible' * 0x30_0000


def compress(compressor: DeflateCompressor | ZstdCompressor, data: bytes, step: int) -> bytes:
    '''Compress data in parts of the given size, and finish the stream.'''
    with compressor:
        return b''.join(compressor.compress(data[x:x + step]) for x in range(0, len(data), step)) + compressor.finish()


def test_versions() -> None:
    '''The versions of the linked libraries MUST be reported, and zstd MUST be the release that RVZSTD requires.'''
    assert ZLIB_VERSION == '1.1.3'
    assert ZSTD_VERSION == '1.5.5'


@pytest.mark.parametrize('data', (b'', b'a', DATA[:0x1_0000], DATA))
@pytest.mark.parametrize('level', (1, 9))
def test_deflate(data: bytes, level: int) -> None:
    '''Raw deflate streams MUST decode to the input, and MUST NOT depend on how the input is split.'''
    expected = compress(DeflateCompressor(level), data, max(len(data), 1))

    assert compress(DeflateCompressor(level), data, 0x1_0000) == expected
    assert compress(DeflateCompressor(level), data, 0x3FF) == expected
    assert zlib.decompress(expected, -15) == data


@pytest.mark.parametrize('data', (b'', b'a', DATA[:0x1_0000], DATA))
def test_deflate_reference(data: bytes) -> None:
    '''At level 9, raw deflate streams MUST match those of later releases of zlib, which zlib-ng does not reproduce.'''
    reference = zlib.compressobj(9, zlib.DEFLATED, -15, 8, zlib.Z_DEFAULT_STRATEGY)
    output = compress(DeflateCompressor(9), data, 0x1_0000)

    assert zlib.decompress(output, -15) == data

    if 'zlib-ng' not in zlib.ZLIB_RUNTIME_VERSION:
        assert output == reference.compress(data) + reference.flush()


def test_deflate_default_level() -> None:
    '''The default compression level MUST be 9.'''
    assert compress(DeflateCompressor(), DATA, 0x10_0000) == compress(DeflateCompressor(9), DATA, 0x10_0000)


def test_deflate_invalid_level() -> None:
    '''Errors reported by zlib MUST raise CompressionError.'''
    with pytest.raises(CompressionError):
        DeflateCompressor(10)

    assert issubclass(CompressionError, RuntimeError)


@pytest.mark.parametrize('data', (b'', b'a', DATA))
def test_zstd(data: bytes) -> None:
    '''zstd frames MUST decompress to the input, without recording its size.'''
    frame = compress(ZstdCompressor(19, workers=2), data, 0x1_0000)

    assert zstd.decompress(frame) == data
    assert zstd.get_frame_info(frame).decompressed_size is None


def test_zstd_multithreaded_deterministic() -> None:
    '''In the multithreaded mode, frames MUST NOT depend on the number of workers or on how the input is split.'''
    expected = compress(ZstdCompressor(19, workers=1), DATA, 0x1_0000)

    assert compress(ZstdCompressor(19, workers=4), DATA, 0x10_0000) == expected
    assert compress(ZstdCompressor(19, workers=3), DATA, len(DATA)) == expected


def test_zstd_single_threaded() -> None:
    '''Without workers, frames MUST still decompress to the input.'''
    frame = compress(ZstdCompressor(3, workers=0), DATA[:0x1_0000], 0x1000)

    assert zstd.decompress(frame) == DATA[:0x1_0000]


def test_zstd_attributes() -> None:
    '''The compression level and number of workers MUST be reported.'''
    with ZstdCompressor(19, workers=2) as compressor:
        assert (compressor.level, compressor.workers) == (19, 2)


@pytest.mark.parametrize('level, workers, message', (
    (23, 1, 'compression level'),
    (-(1 << 20), 1, 'compression level'),
    (19, -1, 'must not be negative'),
))
def test_zstd_invalid(level: int, workers: int, message: str) -> None:
    '''Invalid parameters MUST raise ValueError.'''
    with pytest.raises(ValueError, match=message):
        ZstdCompressor(level, workers=workers)


@pytest.mark.parametrize('factory', (DeflateCompressor, lambda: ZstdCompressor(19, workers=1)))
def test_lifecycle(factory: Callable[[], DeflateCompressor | ZstdCompressor]) -> None:
    '''Compressors MUST reject use after finishing or closing, and non-bytes input.'''
    compressor = factory()

    with pytest.raises(TypeError, match='bytes object is required'):
        compressor.compress(cast('bytes', bytearray(b'data')))

    compressor.compress(b'data')
    compressor.finish()

    with pytest.raises(ValueError, match='already finished'):
        compressor.compress(b'data')

    with pytest.raises(ValueError, match='already finished'):
        compressor.finish()

    states = [compressor.closed]
    compressor.close()
    states.append(compressor.closed)
    compressor.close()
    assert states == [False, True]

    with pytest.raises(ValueError, match='is closed'):
        compressor.compress(b'data')


@pytest.mark.parametrize('factory', (DeflateCompressor, lambda: ZstdCompressor(19, workers=1)))
def test_context_manager(factory: Callable[[], DeflateCompressor | ZstdCompressor]) -> None:
    '''Leaving the context MUST close the compressor, discarding an unfinished stream.'''
    with factory() as compressor:
        compressor.compress(b'data')

    assert compressor.closed


def test_import_preserves_free_threading() -> None:
    '''Importing the package on a free-threaded build MUST NOT enable the GIL.'''
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        result = subprocess.run(
            (sys.executable, '-I', '-W', 'error', '-c',
             'import sys; assert not sys._is_gil_enabled(); import frit.native.zip; assert not sys._is_gil_enabled()'),
            capture_output=True, text=True, check=False, timeout=15,
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('factory', (lambda: DeflateCompressor(1), lambda: ZstdCompressor(1, workers=0)))
def test_concurrent_use(factory: Callable[[], DeflateCompressor | ZstdCompressor]) -> None:
    '''Overlapping calls on one compressor from several threads MUST raise RuntimeError and leave it usable.'''
    chunk = random.Random(1).randbytes(0x1_0000)
    workers = 8
    barrier = Barrier(workers)
    failures: list[BaseException] = []
    compressor = factory()

    def run() -> None:
        barrier.wait(timeout=10)
        for _ in range(20):
            try:
                compressor.compress(chunk)
            except BaseException as error:  # noqa: BLE001 - every failure is checked below.
                failures.append(error)

    threads = [Thread(target=run) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(isinstance(error, RuntimeError) and 'already in use' in str(error) for error in failures), failures
    compressor.compress(chunk)
    assert compressor.finish()
    compressor.close()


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
    command = (sys.executable, '-I', '-c', FIRST_USE_SCRIPT, 'frit.native.zip', code, repr(shared))

    for _ in range(FIRST_USE_PROCESSES):
        result = subprocess.run(command, capture_output=True, text=True, check=False)

        if result.returncode != 0:
            break

    return result


@pytest.mark.parametrize('name', ('isolated', 'legacy'))
def test_subinterpreters(name: Literal['isolated', 'legacy']) -> None:
    '''The module MUST work in several subinterpreters at the same time, with a GIL of their own or not.'''
    data = bytes(range(0x100)) * 0x40

    with ZstdCompressor(3, workers=2) as compressor:
        expected = compressor.compress(data) + compressor.finish()

    code = '''if True:
        import zlib
        from frit.native.zip import DeflateCompressor, ZstdCompressor

        with DeflateCompressor(9) as compressor:
            assert zlib.decompress(compressor.compress(data) + compressor.finish(), -15) == data

        with ZstdCompressor(3, workers=2) as compressor:
            assert compressor.compress(data) + compressor.finish() == expected
    '''

    assert run_in_subinterpreters(name, code, {'data': data, 'expected': expected}) == [None, None]


def test_first_use_in_subinterpreters() -> None:
    '''The module MUST work when its first use in the process is by several subinterpreters with a GIL of their own at once.'''
    code = '''if True:
        import zlib
        from compression import zstd
        from frit.native.zip import DeflateCompressor, ZstdCompressor

        data = bytes(range(0x100)) * 0x40

        with DeflateCompressor(9) as compressor:
            assert zlib.decompress(compressor.compress(data) + compressor.finish(), -15) == data

        with ZstdCompressor(3, workers=2) as compressor:
            assert zstd.decompress(compressor.compress(data) + compressor.finish()) == data
    '''

    result = run_first_use(code, {})

    assert result.returncode == 0, result.stderr
