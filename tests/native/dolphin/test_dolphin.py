# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

from contextlib import redirect_stdout
from hashlib import sha1, sha256, shake_256
from io import StringIO
from struct import pack
from typing import TYPE_CHECKING
lazy import _interpreters
lazy import os
lazy import subprocess
lazy import sys

lazy from threading import Thread, stack_size

import pytest

from frit.native.dolphin import (
    DecodeError,
    crypto_implementations,
    deconstruct_wii_sectors,
    decrypt_nfs_blocks,
    decrypt_wii_sectors,
    pack_rvz,
    reconstruct_wii_sectors,
    unpack_purge,
    unpack_rvz,
)

if TYPE_CHECKING:
    from typing import Final, Literal


def test_unpack_mixed_records() -> None:
    seed = bytes(range(68))
    whole = unpack_rvz(pack('>I', 0x80008000) + seed, 0, 0x8000)
    assert whole[:12].hex() == '1d757e0b64346456b7f95f37'  # pragma: allowlist secret

    record = pack('>I', 9) + b'123456789' + pack('>I', 0x80000009) + seed
    assert unpack_rvz(record, 2083 - 9, 18) == b'123456789' + whole[2083:2092]
    assert unpack_rvz(record, -9, 18) == b'123456789' + whole[:9]
    assert unpack_rvz(b'', 0, 0) == b''
    assert unpack_rvz(pack('>I', 0x80000000) + seed, 0, 0) == b''


@pytest.mark.parametrize(('packed', 'size', 'message'), [
    (b'', -1, 'Invalid RVZ decoded size'),
    (b'\0', 1, 'Truncated RVZ packed chunk header'),
    (pack('>I', 0x80000003), 3, 'Truncated RVZ LFG seed'),
    (pack('>I', 3) + b'a', 3, 'Truncated RVZ literal chunk'),
    (pack('>I', 0xffffffff) + bytes(68), 1, 'expected decoded size'),
    (pack('>I', 1) + b'a', 2, 'expected decoded size'),
])
def test_unpack_rejects_malformed_records(packed: bytes, size: int, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        unpack_rvz(packed, 0, size)


def test_wii_full_and_partial_groups() -> None:
    key = bytes(range(16))
    payload = shake_256(b'Wii RVZ benchmark 0').digest(64 * 0x7c00)
    full = reconstruct_wii_sectors(key, payload, b'', 64)
    assert len(full) == 64 * 0x8000
    assert sha256(full).hexdigest() == '4c5434ebec62f8aeff22b22cb2b2aec97230aa5bef76c01236ccae28b7331686'  # pragma: allowlist secret

    exceptions = pack('>H20sH20s', 2, bytes(20), 12, bytes(range(20)))
    partial = reconstruct_wii_sectors(key, b'short', exceptions, 2)
    assert len(partial) == 2 * 0x8000
    assert sha256(partial).hexdigest() == '706bb1d828952f9f54c8b9777f1f48a51d585336cc381c9872696b30ff7e1610'  # pragma: allowlist secret
    assert reconstruct_wii_sectors(key, b'', b'', 0) == b''


@pytest.mark.parametrize(('key', 'exceptions', 'sectors', 'message'), [
    (b'', b'', 1, 'key length'),
    (bytes(16), b'', 65, 'sector count'),
    (bytes(16), b'\x00', 1, 'Truncated Wii hash exception'),
    (bytes(16), pack('>H20s', 0x03ff, bytes(20)), 1, 'outside a sector header'),
    (bytes(16), pack('>H20s', 0x0400, bytes(20)), 1, 'outside a sector header'),
])
def test_wii_rejects_invalid_arguments(key: bytes, exceptions: bytes, sectors: int, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        reconstruct_wii_sectors(key, b'', exceptions, sectors)


def _purge(segments: list[tuple[int, bytes]], prefix: bytes = b'') -> bytes:
    '''Build WIA PURGE data, as described in Dolphin's WIA/RVZ documentation (docs/WiaAndRvz.md).'''
    body = prefix + b''.join(pack('>II', offset, len(data)) + data for offset, data in segments)
    return body + sha1(body).digest()


def test_unpack_purge() -> None:
    data = _purge([(2, b'ab'), (6, b'cd')])
    assert unpack_purge(data, 0, 10) == b'\0\0ab\0\0cd\0\0'
    assert unpack_purge(data, 0, 8) == b'\0\0ab\0\0cd'

    prefixed = _purge([(0, b'xyz')], b'\x00\x01\x02\x03')
    assert unpack_purge(prefixed, 4, 4) == b'xyz\0'
    assert unpack_purge(_purge([]), 0, 3) == bytes(3)


@pytest.mark.parametrize(('data', 'start', 'size', 'error', 'message'), [
    (_purge([]), 0, -1, DecodeError, 'Invalid WIA PURGE decoded size'),
    (b'short', 0, 0, DecodeError, 'Truncated WIA PURGE data'),
    (_purge([]), 1, 0, DecodeError, 'Truncated WIA PURGE data'),
    (_purge([]), -1, 0, DecodeError, 'Truncated WIA PURGE data'),
    (b'\0' * 4 + sha1(b'\0' * 4).digest(), 0, 0, DecodeError, 'Truncated WIA PURGE segment header'),
    (pack('>II', 0, 5) + b'ab' + sha1(pack('>II', 0, 5) + b'ab').digest(), 0, 8, DecodeError, 'Truncated WIA PURGE segment$'),
    (_purge([(4, b'ab'), (2, b'cd')]), 0, 8, DecodeError, 'Invalid WIA PURGE segment'),
    (_purge([(9, b'')]), 0, 8, DecodeError, 'Invalid WIA PURGE segment'),
    (_purge([(7, b'ab')]), 0, 8, DecodeError, 'Invalid WIA PURGE segment'),
    (_purge([(0, b'ab')])[:-1] + b'\0', 0, 2, DecodeError, 'SHA-1 mismatch'),
])
def test_unpack_purge_rejects_malformed_data(data: bytes, start: int, size: int, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        unpack_purge(data, start, size)


def test_decrypt_wii_sectors_reverses_reconstruction() -> None:
    key = bytes(range(16))
    payload = shake_256(b'Wii sectors').digest(3 * 0x7c00)
    assert decrypt_wii_sectors(key, reconstruct_wii_sectors(key, payload, b'', 3)) == payload
    assert decrypt_wii_sectors(key, b'') == b''


@pytest.mark.parametrize(('key', 'data', 'message'), [
    (b'', b'', 'key length'),
    (bytes(16), bytes(0x7fff), 'whole number of sectors'),
])
def test_decrypt_wii_sectors_rejects_invalid_arguments(key: bytes, data: bytes, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        decrypt_wii_sectors(key, data)


def test_decrypt_nfs_blocks() -> None:
    # The expected digest was computed with an independent AES-128-CBC implementation, using the big endian index of
    # each block as the low 8 bytes of its IV, as described for Dolphin's NFS reader (Source/Core/DiscIO/NFSBlob.cpp).
    data = shake_256(b'NFS blocks').digest(3 * 0x8000)
    out = decrypt_nfs_blocks(bytes(range(16)), data, 0x1_0000_0005)
    assert sha256(out).hexdigest() == 'df4e9cd32c5e37e0b079f8746b29703cbb6647b0ccadccd526ff38f048f660ba'  # pragma: allowlist secret
    assert decrypt_nfs_blocks(bytes(16), b'', 0) == b''


@pytest.mark.parametrize(('key', 'data', 'message'), [
    (b'', b'', 'key length'),
    (bytes(16), bytes(0x7fff), 'whole number of blocks'),
])
def test_decrypt_nfs_blocks_rejects_invalid_arguments(key: bytes, data: bytes, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        decrypt_nfs_blocks(key, data, 0)


def test_pack_rvz_roundtrip_and_non_junk() -> None:
    seed = bytes(range(68))
    junk = unpack_rvz(pack('>I', 0x80008000) + seed, 0, 0x8000)

    # Non-junk returns None
    assert pack_rvz(b'short', 0) is None
    assert pack_rvz(b'A' * 0x8000, 0) is None

    # Full junk block packs to 4 + 68 bytes
    packed = pack_rvz(junk, 0)
    assert packed is not None
    assert len(packed) == 72
    assert unpack_rvz(packed, 0, 0x8000) == junk

    # Mixed literal + junk + trailing literal with unaligned data_offset
    prefix = b'HEADER' * 100
    suffix = b'TRAILER' * 50
    offset = 0x8000 - len(prefix)
    mixed = prefix + junk + suffix
    packed_mixed = pack_rvz(mixed, offset)
    assert packed_mixed is not None
    assert unpack_rvz(packed_mixed, offset, len(mixed)) == mixed


def test_deconstruct_wii_sectors_roundtrip() -> None:
    key = bytes(range(16))
    payload = shake_256(b'Wii deconstruct').digest(64 * 0x7c00)
    exceptions = pack('>H20sH20s', 0, bytes(range(20)), 0x0340, bytes(20))

    enc_full = reconstruct_wii_sectors(key, payload, exceptions, 64)
    dec_payload, dec_exc = deconstruct_wii_sectors(key, enc_full)
    assert dec_payload == payload
    assert reconstruct_wii_sectors(key, dec_payload, dec_exc, 64) == enc_full

    enc_partial = reconstruct_wii_sectors(key, payload[:3 * 0x7c00], b'', 3)
    dec_p, dec_e = deconstruct_wii_sectors(key, enc_partial)
    assert dec_p == payload[:3 * 0x7c00]
    assert dec_e == b''
    assert reconstruct_wii_sectors(key, dec_p, dec_e, 3) == enc_partial

    assert deconstruct_wii_sectors(key, b'') == (b'', b'')


@pytest.mark.parametrize(('key', 'data', 'message'), [
    (b'', b'', 'key length'),
    (bytes(16), bytes(0x7fff), 'whole number of sectors'),
    (bytes(16), bytes(65 * 0x8000), 'sector count'),
])
def test_deconstruct_wii_sectors_rejects_invalid_arguments(key: bytes, data: bytes, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        deconstruct_wii_sectors(key, data)


def test_small_thread_stack() -> None:
    '''Every function MUST work on threads with a small stack, such as those of musl, whose default is 128 KiB.'''
    key = bytes(range(16))
    payload = bytes(range(0x100)) * (64 * 0x7c00 // 0x100)
    junk = unpack_rvz(pack('>I', 0x80008000) + bytes(range(68)), 0, 0x8000)
    results: list[object] = []

    def run() -> None:
        encrypted = reconstruct_wii_sectors(key, payload, b'', 64)
        results.append(deconstruct_wii_sectors(key, encrypted) == (payload, b''))
        packed = pack_rvz(junk, 0)
        results.append(packed is not None and unpack_rvz(packed, 0, 0x8000) == junk)

    previous = stack_size(0x10000)

    try:
        thread = Thread(target=run)
        thread.start()
        thread.join()
    finally:
        stack_size(previous)

    assert results == [True, True]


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
    command = (sys.executable, '-I', '-c', FIRST_USE_SCRIPT, 'frit.native.dolphin', code, repr(shared))

    for _ in range(FIRST_USE_PROCESSES):
        result = subprocess.run(command, capture_output=True, text=True, check=False)

        if result.returncode != 0:
            break

    return result


@pytest.mark.parametrize('name', ('isolated', 'legacy'))
def test_subinterpreters(name: Literal['isolated', 'legacy']) -> None:
    '''The module MUST work in several subinterpreters at the same time, with a GIL of their own or not.'''
    key = bytes(range(16))
    payload = bytes(range(0x100)) * (3 * 0x7c00 // 0x100)
    code = '''if True:
        from frit.native.dolphin import deconstruct_wii_sectors, reconstruct_wii_sectors

        encrypted = reconstruct_wii_sectors(key, payload, b'', 3)
        assert encrypted == expected
        assert deconstruct_wii_sectors(key, encrypted) == (payload, b'')
    '''
    shared: dict[str, object] = {'key': key, 'payload': payload, 'expected': reconstruct_wii_sectors(key, payload, b'', 3)}

    assert run_in_subinterpreters(name, code, shared) == [None, None]


def test_first_use_in_subinterpreters() -> None:
    '''The module MUST work when its first use in the process is by several subinterpreters with a GIL of their own at once.'''
    code = '''if True:
        from frit.native.dolphin import DecodeError, deconstruct_wii_sectors, reconstruct_wii_sectors, unpack_rvz

        key = bytes(range(16))
        payload = bytes(range(0x100)) * (3 * 0x7c00 // 0x100)
        assert deconstruct_wii_sectors(key, reconstruct_wii_sectors(key, payload, b'', 3)) == (payload, b'')
        try:
            unpack_rvz(b'', 0, 1)
        except DecodeError as exc:
            assert 'expected decoded size' in str(exc)
        else:
            raise AssertionError('expected DecodeError')
    '''

    result = run_first_use(code, {})

    assert result.returncode == 0, result.stderr


def test_concurrent_use_keeps_free_threaded_python_gil_disabled() -> None:
    '''Import the extension in a fresh process and exercise it from several threads.'''
    code = '''if True:
        import sys
        import sysconfig
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from frit.native.dolphin import deconstruct_wii_sectors, reconstruct_wii_sectors

        gil_enabled = not sysconfig.get_config_var('Py_GIL_DISABLED')
        assert sys._is_gil_enabled() == gil_enabled
        key = bytes(range(16))
        payload = bytes(range(0x100)) * (3 * 0x7c00 // 0x100)
        barrier = Barrier(4, timeout=30)

        def run():
            barrier.wait()
            for _ in range(4):
                encrypted = reconstruct_wii_sectors(key, payload, b'', 3)
                assert deconstruct_wii_sectors(key, encrypted) == (payload, b'')
                assert sys._is_gil_enabled() == gil_enabled

        with ThreadPoolExecutor(max_workers=4) as pool:
            for task in [pool.submit(run) for _ in range(4)]:
                task.result()
    '''
    result = subprocess.run((sys.executable, '-I', '-c', code), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_crypto_implementations() -> None:
    implementations = crypto_implementations()
    assert set(implementations) == {'aes', 'sha1', 'sha1_many'}
    assert all(isinstance(name, str) and name for name in implementations.values())


# Runs every function that uses SHA-1 or AES, and prints the SHA-256 digests of their results followed by the
# implementations used. Run in the process of the tests, it gives the results of the implementations selected there, which
# the other tests check against known values; run in a process of its own, with processor features disabled, it gives those
# of the implementations selected without them.
CRYPTO_SCRIPT: Final = '''if True:
    from hashlib import sha1, sha256, shake_256
    from struct import pack

    from frit.native.dolphin import (
        crypto_implementations, deconstruct_wii_sectors, decrypt_nfs_blocks, decrypt_wii_sectors, reconstruct_wii_sectors,
        unpack_purge,
    )

    key = bytes(range(16))
    payload = shake_256(b'Wii RVZ benchmark 0').digest(64 * 0x7c00)
    full = reconstruct_wii_sectors(key, payload, b'', 64)
    exceptions = pack('>H20sH20s', 2, bytes(20), 12, bytes(range(20)))
    # A WIA PURGE segment, followed by the SHA-1 of the data, as built by _purge().
    purge = pack('>II', 0, 1000) + shake_256(b'PURGE').digest(1000)
    results = (
        full,
        reconstruct_wii_sectors(key, b'short', exceptions, 2),
        reconstruct_wii_sectors(key, payload[:5 * 0x7c00], exceptions, 5),
        decrypt_wii_sectors(key, full),
        *deconstruct_wii_sectors(key, full),
        decrypt_nfs_blocks(key, shake_256(b'NFS blocks').digest(3 * 0x8000), 0x1_0000_0005),
        unpack_purge(purge + sha1(purge).digest(), 0, 1000),
    )
    print(' '.join(sha256(result).hexdigest() for result in results))
    print(','.join(crypto_implementations()[name] for name in ('sha1', 'sha1_many', 'aes')))
'''


# Processor features to disable, in the order that the implementations using them are preferred in, so that each step
# makes the library fall back to the next implementation where the processor has the features.
CRYPTO_FEATURES: Final = ('avx2', 'shani', 'avx', 'aesni', 'armv8-sha1', 'neon', 'armv8-aes')


@pytest.mark.parametrize('disabled', range(len(CRYPTO_FEATURES) + 1))
def test_crypto_fallbacks(disabled: int) -> None:
    '''Every implementation of SHA-1 and AES MUST produce the same results, and disabled processor features MUST NOT be used.'''
    names = CRYPTO_FEATURES[:disabled]
    environment = {**os.environ, 'FRIT_NATIVE_CRYPTO_DISABLE': ','.join(names)}
    result = subprocess.run((sys.executable, '-I', '-c', CRYPTO_SCRIPT), capture_output=True, text=True, check=False, env=environment)

    assert result.returncode == 0, result.stderr
    digests, used_names = result.stdout.splitlines()
    expected = StringIO()
    with redirect_stdout(expected):
        exec(CRYPTO_SCRIPT, {})  # noqa: S102  # nosec B102  # the script is a constant of this module
    assert digests == expected.getvalue().splitlines()[0]
    used = set(used_names.split(','))
    assert not used & set(names)
    if disabled == len(CRYPTO_FEATURES):
        assert used == {'generic'}
