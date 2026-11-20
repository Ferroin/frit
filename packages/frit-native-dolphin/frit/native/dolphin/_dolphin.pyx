# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# cython: language_level=3, freethreading_compatible=False, subinterpreters_compatible=shared_gil

'''Codecs for the RVZ, WIA, and NFS disc image formats used by Dolphin.

   Every function works only on its arguments and on state of its own, so
   all of them are safe to call from several threads at once. The GIL is
   released while the data is processed, except during the wolfCrypt key
   setup, which caches the result of its first CPU feature check in global
   state that is not synchronized. A key is therefore set up once while the
   module is executed, so that the check is normally complete before keys
   are set up anywhere else. The module relies on the GIL for the rest, and
   is not marked as compatible with free-threaded builds.

   The module can be imported into several interpreters of one process,
   as long as they share the GIL of the main interpreter.'''

cimport cython
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize
from libc.stdint cimport uint32_t
from libc.stdlib cimport free, malloc
from libc.string cimport memcmp, memcpy, memset

cdef extern from 'wolfssl/wolfcrypt/aes.h' nogil:
    ctypedef struct Aes:
        pass

    enum:
        AES_ENCRYPTION
        AES_DECRYPTION

    int wc_AesInit(Aes* aes, void* heap, int device_id)
    void wc_AesFree(Aes* aes)
    int wc_AesSetKey(Aes* aes, const unsigned char* key, uint32_t size, const unsigned char* iv, int direction)
    int wc_AesSetIV(Aes* aes, const unsigned char* iv)
    int wc_AesCbcEncrypt(Aes* aes, unsigned char* out, const unsigned char* data, uint32_t size)
    int wc_AesCbcDecrypt(Aes* aes, unsigned char* out, const unsigned char* data, uint32_t size)

cdef extern from 'wolfssl/wolfcrypt/sha.h' nogil:
    ctypedef struct wc_Sha:
        pass

    int wc_InitSha(wc_Sha* sha)
    int wc_ShaUpdate(wc_Sha* sha, const unsigned char* data, uint32_t size)
    int wc_ShaFinal(wc_Sha* sha, unsigned char* hash_output)
    void wc_ShaFree(wc_Sha* sha)

cdef extern from 'wolfssl/wolfcrypt/types.h':
    enum:
        INVALID_DEVID

cdef enum:
    _STATE_WORDS = 521
    _SEED_WORDS = 17
    _LAG = 32
    _RESTART_INTERVAL = 0x8000
    _SECTOR_BYTES = 0x8000
    _HEADER_BYTES = 0x400
    _PAYLOAD_BYTES = 0x7C00
    _SECTORS = 64
    _DIGEST_BYTES = 20
    _H0_COUNT = 31
    _TABLE_COUNT = 8
    _H0_BYTES = _H0_COUNT * _DIGEST_BYTES
    _TABLE_BYTES = _TABLE_COUNT * _DIGEST_BYTES
    _IV_OFFSET = 0x03d0
    _IV_BYTES = 16
    _SEGMENT_HEADER_BYTES = 8
    _H1_OFFSET = 0x0280
    _H2_OFFSET = 0x0340
    _SECTOR_HASH_COUNT = _H0_COUNT + _TABLE_COUNT + _TABLE_COUNT
    _EXCEPT_RECORD_BYTES = 2 + _DIGEST_BYTES


ctypedef struct _HashGroup:
    # The hash tables of a hash group and the sector headers holding them. They are too large to be kept on the
    # stack of threads with a small one, such as those of musl, and are therefore allocated on the heap.
    unsigned char h0[_SECTORS][_H0_BYTES]
    unsigned char h1[_TABLE_COUNT][_TABLE_BYTES]
    unsigned char h2[_TABLE_BYTES]
    unsigned char headers[_SECTORS][_HEADER_BYTES]


class DecodeError(ValueError):
    '''Malformed RVZ packing, WIA PURGE data, Wii hash exceptions, or encrypted data.'''


class CryptoError(RuntimeError):
    '''An operation in wolfCrypt failed.'''


cdef void _check_aes_support() noexcept:
    '''Make wolfCrypt check for and cache the support of the CPU for AES instructions.

       wolfCrypt does so during the first key setup in the process, without
       synchronization. Doing it while the module is executed, holding the
       GIL, normally completes it before any other thread, including one of
       another interpreter with a GIL of its own, can set up a key. Only
       the first executions of the module in two such interpreters at the
       same time can still overlap, writing the same values.'''
    cdef Aes aes
    cdef unsigned char key[16]

    memset(key, 0, 16)
    if wc_AesInit(&aes, NULL, INVALID_DEVID) == 0:
        wc_AesSetKey(&aes, key, 16, NULL, AES_ENCRYPTION)
        wc_AesFree(&aes)


_check_aes_support()


cdef uint32_t _read_be32(const unsigned char* src) noexcept nogil:
    return (<uint32_t>src[0] << 24) | (<uint32_t>src[1] << 16) | (<uint32_t>src[2] << 8) | src[3]


cdef void _write_be32(unsigned char* dst, uint32_t value) noexcept nogil:
    dst[0] = <unsigned char>(value >> 24)
    dst[1] = <unsigned char>(value >> 16)
    dst[2] = <unsigned char>(value >> 8)
    dst[3] = <unsigned char>value


cdef void _advance(uint32_t* state) noexcept nogil:
    cdef int i
    for i in range(_LAG):
        state[i] ^= state[i + _STATE_WORDS - _LAG]
    for i in range(_LAG, _STATE_WORDS):
        state[i] ^= state[i - _LAG]


# The helpers marked with cdivision use C division, which matches Python division as every operand is non-negative and
# every divisor is a nonzero constant. Python division would need the GIL to report division by zero, which cannot happen.
@cython.cdivision(True)
cdef void _junk(const unsigned char* seed, unsigned char* out, Py_ssize_t size, Py_ssize_t skip) noexcept nogil:
    cdef uint32_t state[_STATE_WORDS]
    cdef int i, word, byte_index, rounds
    cdef uint32_t value
    cdef unsigned char encoded[4]
    cdef Py_ssize_t produced = 0
    cdef Py_ssize_t take

    for i in range(_SEED_WORDS):
        state[i] = _read_be32(seed + 4 * i)
    for i in range(_SEED_WORDS, _STATE_WORDS):
        state[i] = (state[i - 17] << 23) ^ (state[i - 16] >> 9) ^ state[i - 1]

    rounds = <int>(4 + skip // (_STATE_WORDS * 4))
    while rounds:
        _advance(state)
        rounds -= 1

    word = <int>((skip // 4) % _STATE_WORDS)
    byte_index = <int>(skip % 4)
    while produced < size:
        if word == _STATE_WORDS:
            _advance(state)
            word = 0
        value = state[word]
        encoded[0] = <unsigned char>(value >> 24)
        encoded[1] = <unsigned char>(value >> 18)
        encoded[2] = <unsigned char>(value >> 8)
        encoded[3] = <unsigned char>value
        take = min(size - produced, 4 - byte_index)
        memcpy(out + produced, encoded + byte_index, take)
        produced += take
        word += 1
        byte_index = 0


@cython.cdivision(True)
cdef int _unpack(
    const unsigned char* src, Py_ssize_t length, Py_ssize_t offset, Py_ssize_t expected, unsigned char* out,
) noexcept nogil:
    cdef Py_ssize_t position = 0
    cdef Py_ssize_t written = 0
    cdef Py_ssize_t size, stored
    cdef uint32_t header

    while position < length:
        if length - position < 4:
            return 1
        header = _read_be32(src + position)
        position += 4
        size = header & 0x7fffffff
        stored = 4 * _SEED_WORDS if header >> 31 else size
        if stored > length - position:
            return 2 if header >> 31 else 3
        if size > expected - written:
            return 4
        if out != NULL and size:
            if header >> 31:
                _junk(src + position, out + written, size, (offset + written % _RESTART_INTERVAL) % _RESTART_INTERVAL)
            else:
                memcpy(out + written, src + position, size)
        position += stored
        written += size

    return 0 if written == expected else 4


def unpack_rvz(bytes data not None, data_offset, Py_ssize_t expected_size):
    '''Decode one packed group of the given decoded size.'''
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef unsigned char* destination
    cdef Py_ssize_t length = len(data)
    cdef Py_ssize_t offset = data_offset % _RESTART_INTERVAL
    cdef int status
    cdef bytes result

    if expected_size < 0:
        raise DecodeError('Invalid RVZ decoded size')
    with nogil:
        status = _unpack(source, length, offset, expected_size, NULL)
    if status == 1:
        raise DecodeError('Truncated RVZ packed chunk header')
    if status == 2:
        raise DecodeError('Truncated RVZ LFG seed')
    if status == 3:
        raise DecodeError('Truncated RVZ literal chunk')
    if status:
        raise DecodeError('RVZ packed data does not match its expected decoded size')

    result = PyBytes_FromStringAndSize(NULL, expected_size)
    destination = <unsigned char*>PyBytes_AsString(result)
    with nogil:
        _unpack(source, length, offset, expected_size, destination)
    return result


cdef int _digest(const unsigned char* data, uint32_t size, unsigned char* dest) noexcept nogil:
    cdef wc_Sha sha
    cdef int status = wc_InitSha(&sha)
    if status == 0:
        status = wc_ShaUpdate(&sha, data, size)
        if status == 0:
            status = wc_ShaFinal(&sha, dest)
        wc_ShaFree(&sha)
    return status


@cython.cdivision(True)
cdef int _reconstruct(
    Aes* aes, _HashGroup* group, const unsigned char* data, const unsigned char* overrides, Py_ssize_t overrides_size,
    int sectors, unsigned char* output,
) noexcept nogil:
    cdef unsigned char zero_block[_HEADER_BYTES]
    cdef unsigned char zero_digest[_DIGEST_BYTES]
    cdef unsigned char* sector
    cdef int i, j, status, offset
    cdef Py_ssize_t entry

    memset(zero_block, 0, _HEADER_BYTES)
    if sectors < _SECTORS:
        status = _digest(zero_block, _HEADER_BYTES, zero_digest)
        if status:
            return status
    for i in range(_SECTORS):
        for j in range(_H0_COUNT):
            if i < sectors:
                status = _digest(data + i * _PAYLOAD_BYTES + j * _HEADER_BYTES, _HEADER_BYTES, group.h0[i] + j * _DIGEST_BYTES)
                if status:
                    return status
            else:
                memcpy(group.h0[i] + j * _DIGEST_BYTES, zero_digest, _DIGEST_BYTES)
        status = _digest(group.h0[i], _H0_BYTES, group.h1[i // _TABLE_COUNT] + (i % _TABLE_COUNT) * _DIGEST_BYTES)
        if status:
            return status
    for i in range(_TABLE_COUNT):
        status = _digest(group.h1[i], _TABLE_BYTES, group.h2 + i * _DIGEST_BYTES)
        if status:
            return status

    for i in range(sectors):
        memset(group.headers[i], 0, _HEADER_BYTES)
        memcpy(group.headers[i], group.h0[i], _H0_BYTES)
        memcpy(group.headers[i] + 0x0280, group.h1[i // _TABLE_COUNT], _TABLE_BYTES)
        memcpy(group.headers[i] + 0x0340, group.h2, _TABLE_BYTES)

    entry = 0
    while entry < overrides_size:
        offset = (<int>overrides[entry] << 8) | overrides[entry + 1]
        memcpy(group.headers[offset // _HEADER_BYTES] + offset % _HEADER_BYTES, overrides + entry + 2, _DIGEST_BYTES)
        entry += 2 + _DIGEST_BYTES

    for i in range(sectors):
        sector = output + i * _SECTOR_BYTES
        status = wc_AesSetIV(aes, zero_block)
        if status == 0:
            status = wc_AesCbcEncrypt(aes, sector, group.headers[i], _HEADER_BYTES)
        if status == 0:
            status = wc_AesSetIV(aes, sector + 0x03d0)
        if status == 0:
            status = wc_AesCbcEncrypt(aes, sector + _HEADER_BYTES, data + i * _PAYLOAD_BYTES, _PAYLOAD_BYTES)
        if status:
            return status
    return 0


def reconstruct_wii_sectors(bytes key not None, bytes payload not None, bytes exceptions not None, int sectors):
    '''Reconstruct a Wii hash group with packed 2-byte offset and 20-byte exception records.'''
    cdef Aes aes
    cdef int status, offset
    cdef Py_ssize_t entry
    cdef Py_ssize_t exception_size = len(exceptions)
    cdef const unsigned char* overrides = <const unsigned char*>PyBytes_AsString(exceptions)
    cdef const unsigned char* data
    cdef const unsigned char* key_data = <const unsigned char*>PyBytes_AsString(key)
    cdef unsigned char* destination
    cdef _HashGroup* group
    cdef bytes result

    if len(key) != 16:
        raise DecodeError('Invalid Wii partition key length')
    if not 0 <= sectors <= _SECTORS:
        raise DecodeError('Invalid Wii hash group sector count')
    if exception_size % (2 + _DIGEST_BYTES):
        raise DecodeError('Truncated Wii hash exception record')
    for entry in range(0, exception_size, 2 + _DIGEST_BYTES):
        offset = (<int>overrides[entry] << 8) | overrides[entry + 1]
        if offset // _HEADER_BYTES >= sectors or offset % _HEADER_BYTES > _HEADER_BYTES - _DIGEST_BYTES:
            raise DecodeError('Wii hash exception lies outside a sector header')
    if len(payload) < sectors * _PAYLOAD_BYTES:
        payload = payload.ljust(sectors * _PAYLOAD_BYTES, b'\0')
    data = <const unsigned char*>PyBytes_AsString(payload)
    result = PyBytes_FromStringAndSize(NULL, sectors * _SECTOR_BYTES)
    destination = <unsigned char*>PyBytes_AsString(result)
    group = <_HashGroup*>malloc(sizeof(_HashGroup))
    if group == NULL:
        raise MemoryError()
    # wolfCrypt caches its first AES feature check during key setup, which _check_aes_support() normally completed.
    status = wc_AesInit(&aes, NULL, INVALID_DEVID)
    if status == 0:
        status = wc_AesSetKey(&aes, key_data, 16, NULL, AES_ENCRYPTION)
        if status == 0:
            with nogil:
                status = _reconstruct(&aes, group, data, overrides, exception_size, sectors, destination)
        wc_AesFree(&aes)
    free(group)
    if status:
        raise CryptoError(f'Wii hash group reconstruction failed ({status})')
    return result


cdef int _purge(
    const unsigned char* src, Py_ssize_t start, Py_ssize_t end, Py_ssize_t expected, unsigned char* out,
) noexcept nogil:
    cdef Py_ssize_t position = start
    cdef Py_ssize_t written = 0
    cdef Py_ssize_t offset, size

    while position < end:
        if end - position < _SEGMENT_HEADER_BYTES:
            return 1
        offset = _read_be32(src + position)
        size = _read_be32(src + position + 4)
        position += _SEGMENT_HEADER_BYTES
        if size > end - position:
            return 2
        if offset < written or offset > expected or size > expected - offset:
            return 3
        if out != NULL:
            memset(out + written, 0, offset - written)
            memcpy(out + offset, src + position, size)
        position += size
        written = offset + size

    if out != NULL:
        memset(out + written, 0, expected - written)
    return 0


def unpack_purge(bytes data not None, Py_ssize_t start, Py_ssize_t expected_size):
    '''Decode WIA PURGE segments starting at `start` and check the SHA-1 hash that ends the data.'''
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef Py_ssize_t end = len(data) - _DIGEST_BYTES
    cdef unsigned char digest[_DIGEST_BYTES]
    cdef unsigned char* destination
    cdef int status
    cdef bytes result

    if expected_size < 0:
        raise DecodeError('Invalid WIA PURGE decoded size')
    if start < 0 or start > end or end > 0xffffffff:
        raise DecodeError('Truncated WIA PURGE data')
    with nogil:
        status = _purge(source, start, end, expected_size, NULL)
    if status == 1:
        raise DecodeError('Truncated WIA PURGE segment header')
    if status == 2:
        raise DecodeError('Truncated WIA PURGE segment')
    if status:
        raise DecodeError('Invalid WIA PURGE segment')
    with nogil:
        status = _digest(source, <uint32_t>end, digest)
    if status:
        raise CryptoError(f'WIA PURGE hashing failed ({status})')
    if memcmp(digest, source + end, _DIGEST_BYTES):
        raise DecodeError('WIA PURGE data SHA-1 mismatch')

    result = PyBytes_FromStringAndSize(NULL, expected_size)
    destination = <unsigned char*>PyBytes_AsString(result)
    with nogil:
        _purge(source, start, end, expected_size, destination)
    return result


cdef int _decrypt_sectors(Aes* aes, const unsigned char* data, Py_ssize_t sectors, unsigned char* output) noexcept nogil:
    cdef Py_ssize_t i
    cdef int status

    for i in range(sectors):
        status = wc_AesSetIV(aes, data + i * _SECTOR_BYTES + _IV_OFFSET)
        if status == 0:
            status = wc_AesCbcDecrypt(aes, output + i * _PAYLOAD_BYTES, data + i * _SECTOR_BYTES + _HEADER_BYTES, _PAYLOAD_BYTES)
        if status:
            return status
    return 0


def decrypt_wii_sectors(bytes key not None, bytes data not None):
    '''Decrypt the data of consecutive encrypted Wii sectors with the IVs stored in their hash headers.'''
    cdef Aes aes
    cdef int status
    cdef Py_ssize_t sectors = len(data) // _SECTOR_BYTES
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef const unsigned char* key_data = <const unsigned char*>PyBytes_AsString(key)
    cdef unsigned char* destination
    cdef bytes result

    if len(key) != 16:
        raise DecodeError('Invalid Wii partition key length')
    if len(data) % _SECTOR_BYTES:
        raise DecodeError('Wii sector data is not a whole number of sectors')
    result = PyBytes_FromStringAndSize(NULL, sectors * _PAYLOAD_BYTES)
    destination = <unsigned char*>PyBytes_AsString(result)
    status = wc_AesInit(&aes, NULL, INVALID_DEVID)
    if status == 0:
        status = wc_AesSetKey(&aes, key_data, 16, NULL, AES_DECRYPTION)
        if status == 0:
            with nogil:
                status = _decrypt_sectors(&aes, source, sectors, destination)
        wc_AesFree(&aes)
    if status:
        raise CryptoError(f'Wii sector decryption failed ({status})')
    return result


cdef int _decrypt_blocks(
    Aes* aes, const unsigned char* data, Py_ssize_t blocks, unsigned long long first, unsigned char* output,
) noexcept nogil:
    cdef unsigned char iv[_IV_BYTES]
    cdef unsigned long long index
    cdef Py_ssize_t i
    cdef int j, status

    for i in range(blocks):
        index = first + <unsigned long long>i
        memset(iv, 0, _IV_BYTES)
        for j in range(8):
            iv[_IV_BYTES - 1 - j] = <unsigned char>(index >> (8 * j))
        status = wc_AesSetIV(aes, iv)
        if status == 0:
            status = wc_AesCbcDecrypt(aes, output + i * _SECTOR_BYTES, data + i * _SECTOR_BYTES, _SECTOR_BYTES)
        if status:
            return status
    return 0


def decrypt_nfs_blocks(bytes key not None, bytes data not None, unsigned long long first_block):
    '''Decrypt consecutive NFS blocks, using the big endian index of each block on the disc as its IV.'''
    cdef Aes aes
    cdef int status
    cdef Py_ssize_t blocks = len(data) // _SECTOR_BYTES
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef const unsigned char* key_data = <const unsigned char*>PyBytes_AsString(key)
    cdef unsigned char* destination
    cdef bytes result

    if len(key) != 16:
        raise DecodeError('Invalid NFS key length')
    if len(data) % _SECTOR_BYTES:
        raise DecodeError('NFS data is not a whole number of blocks')
    result = PyBytes_FromStringAndSize(NULL, len(data))
    destination = <unsigned char*>PyBytes_AsString(result)
    status = wc_AesInit(&aes, NULL, INVALID_DEVID)
    if status == 0:
        status = wc_AesSetKey(&aes, key_data, 16, NULL, AES_DECRYPTION)
        if status == 0:
            with nogil:
                status = _decrypt_blocks(&aes, source, blocks, first_block, destination)
        wc_AesFree(&aes)
    if status:
        raise CryptoError(f'NFS block decryption failed ({status})')
    return result


cdef void _backward(uint32_t* state) noexcept nogil:
    cdef int i
    for i in range(_STATE_WORDS - 1, _LAG - 1, -1):
        state[i] ^= state[i - _LAG]
    for i in range(_LAG - 1, -1, -1):
        state[i] ^= state[i + _STATE_WORDS - _LAG]


cdef int _find_lfg_seed(
    const unsigned char* block, Py_ssize_t block_len, unsigned char* seed_out, unsigned char* check,
) noexcept nogil:
    '''Find the seed of the LFG junk in a block, using `check`, of _RESTART_INTERVAL bytes, to verify it.'''
    cdef uint32_t state[_STATE_WORDS]
    cdef uint32_t expected_word, bits
    cdef int i, k

    if block_len < 4 * _STATE_WORDS or block_len > _RESTART_INTERVAL:
        return 0

    for i in range(_STATE_WORDS):
        if (block[4 * i] & 0x03) != (block[4 * i + 1] >> 6):
            return 0
        state[i] = (
            (<uint32_t>block[4 * i] << 24)
            | ((<uint32_t>block[4 * i + 1] & 0x3f) << 18)
            | (<uint32_t>block[4 * i + 2] << 8)
            | <uint32_t>block[4 * i + 3]
        )

    for _ in range(4):
        _backward(state)

    for i in range(_SEED_WORDS, _STATE_WORDS):
        expected_word = (state[i - 17] << 23) ^ (state[i - 16] >> 9) ^ state[i - 1]
        if (state[i] ^ expected_word) & 0xfffcfe7fU:
            return 0

    state[0] &= 0xfffcffffU
    for k in range(1, _SEED_WORDS):
        i = k + 16
        bits = (state[i] ^ (state[i - 17] << 23) ^ state[i - 1]) & 0x0180U
        state[k] = (state[k] & 0xfffcffffU) | (bits << 9)

    for i in range(_SEED_WORDS):
        _write_be32(seed_out + 4 * i, state[i])

    _junk(seed_out, check, block_len, 0)
    return 1 if memcmp(check, block, block_len) == 0 else 0


@cython.cdivision(True)
cdef Py_ssize_t _pack_rvz_impl(
    const unsigned char* src, Py_ssize_t total, Py_ssize_t offset, unsigned char** out_buf,
) noexcept nogil:
    cdef unsigned char seed[4 * _SEED_WORDS]
    cdef unsigned char* buf = NULL
    # Too large for the stack of threads with a small one, as for _HashGroup.
    cdef unsigned char* check = <unsigned char*>malloc(_RESTART_INTERVAL)
    cdef Py_ssize_t pos = 0
    cdef Py_ssize_t lit_start = 0
    cdef Py_ssize_t out_pos = 0
    cdef Py_ssize_t cur_offset, until_restart, block_len, lit_len

    if check == NULL:
        return -1
    while pos < total:
        cur_offset = (offset + pos) % _RESTART_INTERVAL
        until_restart = _RESTART_INTERVAL - cur_offset
        block_len = until_restart if until_restart < total - pos else total - pos
        if cur_offset == 0 and block_len >= 4 * _STATE_WORDS:
            if _find_lfg_seed(src + pos, block_len, seed, check):
                if buf == NULL:
                    buf = <unsigned char*>malloc(<size_t>total)
                    if buf == NULL:
                        free(check)
                        return -1
                if pos > lit_start:
                    lit_len = pos - lit_start
                    _write_be32(buf + out_pos, <uint32_t>lit_len)
                    out_pos += 4
                    memcpy(buf + out_pos, src + lit_start, lit_len)
                    out_pos += lit_len
                _write_be32(buf + out_pos, 0x80000000U | <uint32_t>block_len)
                out_pos += 4
                memcpy(buf + out_pos, seed, 4 * _SEED_WORDS)
                out_pos += 4 * _SEED_WORDS
                pos += block_len
                lit_start = pos
                continue
        pos += block_len

    free(check)
    if buf == NULL:
        return 0
    if pos > lit_start:
        lit_len = pos - lit_start
        _write_be32(buf + out_pos, <uint32_t>lit_len)
        out_pos += 4
        memcpy(buf + out_pos, src + lit_start, lit_len)
        out_pos += lit_len
    out_buf[0] = buf
    return out_pos


def pack_rvz(bytes data not None, data_offset):
    '''Pack a group of disc or decrypted partition data using RVZ LFG junk detection.

       Returns None if no LFG junk blocks are found.'''
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef Py_ssize_t total = len(data)
    cdef Py_ssize_t offset = data_offset % _RESTART_INTERVAL
    cdef unsigned char* buf = NULL
    cdef Py_ssize_t out_len
    cdef bytes result

    if total < 4 * _STATE_WORDS:
        return None
    with nogil:
        out_len = _pack_rvz_impl(source, total, offset, &buf)
    if out_len < 0:
        raise MemoryError()
    if out_len == 0:
        return None
    result = PyBytes_FromStringAndSize(<const char*>buf, out_len)
    free(buf)
    return result


@cython.cdivision(True)
cdef int _deconstruct(
    Aes* aes, _HashGroup* group, const unsigned char* data, int sectors, unsigned char* payload_out,
    unsigned char* exc_out, Py_ssize_t* exc_count_out,
) noexcept nogil:
    cdef unsigned char zero_block[_HEADER_BYTES]
    cdef unsigned char zero_digest[_DIGEST_BYTES]
    cdef const unsigned char* sector
    cdef Py_ssize_t exc_count = 0
    cdef int i, j, status, off

    memset(zero_block, 0, _HEADER_BYTES)
    for i in range(sectors):
        sector = data + i * _SECTOR_BYTES
        status = wc_AesSetIV(aes, zero_block)
        if status == 0:
            status = wc_AesCbcDecrypt(aes, group.headers[i], sector, _HEADER_BYTES)
        if status == 0:
            status = wc_AesSetIV(aes, sector + _IV_OFFSET)
        if status == 0:
            status = wc_AesCbcDecrypt(aes, payload_out + i * _PAYLOAD_BYTES, sector + _HEADER_BYTES, _PAYLOAD_BYTES)
        if status:
            return status

    if sectors < _SECTORS:
        status = _digest(zero_block, _HEADER_BYTES, zero_digest)
        if status:
            return status
    for i in range(_SECTORS):
        for j in range(_H0_COUNT):
            if i < sectors:
                status = _digest(payload_out + i * _PAYLOAD_BYTES + j * _HEADER_BYTES, _HEADER_BYTES, group.h0[i] + j * _DIGEST_BYTES)
                if status:
                    return status
            else:
                memcpy(group.h0[i] + j * _DIGEST_BYTES, zero_digest, _DIGEST_BYTES)
        status = _digest(group.h0[i], _H0_BYTES, group.h1[i // _TABLE_COUNT] + (i % _TABLE_COUNT) * _DIGEST_BYTES)
        if status:
            return status
    for i in range(_TABLE_COUNT):
        status = _digest(group.h1[i], _TABLE_BYTES, group.h2 + i * _DIGEST_BYTES)
        if status:
            return status

    for i in range(sectors):
        for j in range(_H0_COUNT):
            off = j * _DIGEST_BYTES
            if memcmp(group.headers[i] + off, group.h0[i] + off, _DIGEST_BYTES):
                exc_out[exc_count * _EXCEPT_RECORD_BYTES] = <unsigned char>((i * _HEADER_BYTES + off) >> 8)
                exc_out[exc_count * _EXCEPT_RECORD_BYTES + 1] = <unsigned char>((i * _HEADER_BYTES + off) & 0xff)
                memcpy(exc_out + exc_count * _EXCEPT_RECORD_BYTES + 2, group.headers[i] + off, _DIGEST_BYTES)
                exc_count += 1
        for j in range(_TABLE_COUNT):
            off = _H1_OFFSET + j * _DIGEST_BYTES
            if memcmp(group.headers[i] + off, group.h1[i // _TABLE_COUNT] + j * _DIGEST_BYTES, _DIGEST_BYTES):
                exc_out[exc_count * _EXCEPT_RECORD_BYTES] = <unsigned char>((i * _HEADER_BYTES + off) >> 8)
                exc_out[exc_count * _EXCEPT_RECORD_BYTES + 1] = <unsigned char>((i * _HEADER_BYTES + off) & 0xff)
                memcpy(exc_out + exc_count * _EXCEPT_RECORD_BYTES + 2, group.headers[i] + off, _DIGEST_BYTES)
                exc_count += 1
        for j in range(_TABLE_COUNT):
            off = _H2_OFFSET + j * _DIGEST_BYTES
            if memcmp(group.headers[i] + off, group.h2 + j * _DIGEST_BYTES, _DIGEST_BYTES):
                exc_out[exc_count * _EXCEPT_RECORD_BYTES] = <unsigned char>((i * _HEADER_BYTES + off) >> 8)
                exc_out[exc_count * _EXCEPT_RECORD_BYTES + 1] = <unsigned char>((i * _HEADER_BYTES + off) & 0xff)
                memcpy(exc_out + exc_count * _EXCEPT_RECORD_BYTES + 2, group.headers[i] + off, _DIGEST_BYTES)
                exc_count += 1

    exc_count_out[0] = exc_count
    return 0


def deconstruct_wii_sectors(bytes key not None, bytes data not None):
    '''Decrypt a Wii hash group and return `(decrypted_payload, packed_exceptions)`.'''
    cdef Aes aes
    cdef int status
    cdef Py_ssize_t sectors_ss = len(data) // _SECTOR_BYTES
    cdef int sectors
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef const unsigned char* key_data = <const unsigned char*>PyBytes_AsString(key)
    cdef unsigned char* payload_dest
    cdef unsigned char* exc_buf
    cdef _HashGroup* group
    cdef Py_ssize_t exc_count = 0
    cdef bytes payload_result
    cdef bytes exc_result

    if len(key) != 16:
        raise DecodeError('Invalid Wii partition key length')
    if len(data) % _SECTOR_BYTES:
        raise DecodeError('Wii sector data is not a whole number of sectors')
    if sectors_ss > _SECTORS:
        raise DecodeError('Invalid Wii hash group sector count')
    if sectors_ss == 0:
        return b'', b''

    sectors = <int>sectors_ss
    payload_result = PyBytes_FromStringAndSize(NULL, sectors_ss * _PAYLOAD_BYTES)
    payload_dest = <unsigned char*>PyBytes_AsString(payload_result)
    exc_buf = <unsigned char*>malloc(<size_t>(sectors_ss * _SECTOR_HASH_COUNT * _EXCEPT_RECORD_BYTES))
    if exc_buf == NULL:
        raise MemoryError()
    group = <_HashGroup*>malloc(sizeof(_HashGroup))
    if group == NULL:
        free(exc_buf)
        raise MemoryError()

    status = wc_AesInit(&aes, NULL, INVALID_DEVID)
    if status == 0:
        status = wc_AesSetKey(&aes, key_data, 16, NULL, AES_DECRYPTION)
        if status == 0:
            with nogil:
                status = _deconstruct(&aes, group, source, sectors, payload_dest, exc_buf, &exc_count)
        wc_AesFree(&aes)
    free(group)
    if status:
        free(exc_buf)
        raise CryptoError(f'Wii hash group deconstruction failed ({status})')

    exc_result = PyBytes_FromStringAndSize(<const char*>exc_buf, exc_count * _EXCEPT_RECORD_BYTES)
    free(exc_buf)
    return payload_result, exc_result
