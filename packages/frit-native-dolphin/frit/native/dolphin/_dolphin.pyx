# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# cython: language_level=3, freethreading_compatible=False, subinterpreters_compatible=own_gil

'''Codecs for the RVZ, WIA, and NFS disc image formats used by Dolphin.

   Every function works only on its arguments and on state of its own, so
   all of them are safe to call from several threads at once. The GIL is
   released while the data is processed. The module relies on the GIL for
   the rest, and is not marked as compatible with free-threaded builds.

   SHA-1 and AES come from frit_native_crypto.h, which selects the fastest
   implementation for the processor once per process, in a call that every
   execution of the module waits for, before anything else can use them. The
   module can therefore be imported into several interpreters of one
   process, including subinterpreters with a GIL of their own.'''

cimport cython
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize
from libc.stdint cimport uint32_t
from libc.stdlib cimport free, malloc
from libc.string cimport memcmp, memcpy, memset

cdef extern from '_dolphin_prepare.h' nogil:
    void frit_native_dolphin_prepare()


cdef extern from 'frit_native_crypto.h' nogil:
    ctypedef enum frit_native_crypto_primitive:
        FRIT_NATIVE_CRYPTO_SHA1
        FRIT_NATIVE_CRYPTO_SHA1_MANY
        FRIT_NATIVE_CRYPTO_AES

    ctypedef struct frit_native_crypto_aes128_key:
        pass

    const char* frit_native_crypto_implementation(frit_native_crypto_primitive primitive)
    void frit_native_crypto_sha1(const unsigned char* data, size_t size, unsigned char* digest)
    void frit_native_crypto_sha1_many(const unsigned char* data, size_t stride, size_t size, size_t count, unsigned char* digests)
    void frit_native_crypto_aes128_expand(frit_native_crypto_aes128_key* key, const unsigned char* raw)
    void frit_native_crypto_aes128_cbc_encrypt(
        const frit_native_crypto_aes128_key* key, unsigned char* iv, const unsigned char* data, unsigned char* out, size_t size,
    )
    void frit_native_crypto_aes128_cbc_decrypt(
        const frit_native_crypto_aes128_key* key, unsigned char* iv, const unsigned char* data, unsigned char* out, size_t size,
    )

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
    '''A cryptographic operation failed.

       None of the current implementations can fail, so it is not raised. It is kept so that callers do not need to change
       if one that can is added.'''


frit_native_dolphin_prepare()


def crypto_implementations():
    '''Return the names of the implementations of SHA-1, of SHA-1 over many messages at once, and of AES that are used.

       "generic" is the portable implementation, and the others are named after the processor feature they use.'''
    return {
        'sha1': frit_native_crypto_implementation(FRIT_NATIVE_CRYPTO_SHA1).decode('ascii'),
        'sha1_many': frit_native_crypto_implementation(FRIT_NATIVE_CRYPTO_SHA1_MANY).decode('ascii'),
        'aes': frit_native_crypto_implementation(FRIT_NATIVE_CRYPTO_AES).decode('ascii'),
    }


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


cdef void _hash_group(_HashGroup* group, const unsigned char* payload, int sectors) noexcept nogil:
    '''Compute the hash tables of a group from the payload of its first `sectors` sectors, the rest being zero.'''
    cdef unsigned char zero_block[_HEADER_BYTES]
    cdef unsigned char zero_digest[_DIGEST_BYTES]
    cdef int i, j

    # The H0 digests of all sectors, and the H1 and H2 tables, are stored contiguously, in the order they are computed in.
    frit_native_crypto_sha1_many(payload, _HEADER_BYTES, _HEADER_BYTES, <size_t>(sectors * _H0_COUNT), &group.h0[0][0])
    if sectors < _SECTORS:
        memset(zero_block, 0, _HEADER_BYTES)
        frit_native_crypto_sha1(zero_block, _HEADER_BYTES, zero_digest)
        for i in range(sectors, _SECTORS):
            for j in range(_H0_COUNT):
                memcpy(group.h0[i] + j * _DIGEST_BYTES, zero_digest, _DIGEST_BYTES)
    frit_native_crypto_sha1_many(&group.h0[0][0], _H0_BYTES, _H0_BYTES, _SECTORS, &group.h1[0][0])
    frit_native_crypto_sha1_many(&group.h1[0][0], _TABLE_BYTES, _TABLE_BYTES, _TABLE_COUNT, group.h2)


@cython.cdivision(True)
cdef void _reconstruct(
    const frit_native_crypto_aes128_key* key, _HashGroup* group, const unsigned char* data, const unsigned char* overrides,
    Py_ssize_t overrides_size, int sectors, unsigned char* output,
) noexcept nogil:
    cdef unsigned char iv[_IV_BYTES]
    cdef unsigned char* sector
    cdef int i, offset
    cdef Py_ssize_t entry

    _hash_group(group, data, sectors)
    for i in range(sectors):
        memset(group.headers[i], 0, _HEADER_BYTES)
        memcpy(group.headers[i], group.h0[i], _H0_BYTES)
        memcpy(group.headers[i] + _H1_OFFSET, group.h1[i // _TABLE_COUNT], _TABLE_BYTES)
        memcpy(group.headers[i] + _H2_OFFSET, group.h2, _TABLE_BYTES)

    entry = 0
    while entry < overrides_size:
        offset = (<int>overrides[entry] << 8) | overrides[entry + 1]
        memcpy(group.headers[offset // _HEADER_BYTES] + offset % _HEADER_BYTES, overrides + entry + 2, _DIGEST_BYTES)
        entry += 2 + _DIGEST_BYTES

    for i in range(sectors):
        sector = output + i * _SECTOR_BYTES
        memset(iv, 0, _IV_BYTES)
        frit_native_crypto_aes128_cbc_encrypt(key, iv, group.headers[i], sector, _HEADER_BYTES)
        memcpy(iv, sector + _IV_OFFSET, _IV_BYTES)
        frit_native_crypto_aes128_cbc_encrypt(key, iv, data + i * _PAYLOAD_BYTES, sector + _HEADER_BYTES, _PAYLOAD_BYTES)


def reconstruct_wii_sectors(bytes key not None, bytes payload not None, bytes exceptions not None, int sectors):
    '''Reconstruct a Wii hash group with packed 2-byte offset and 20-byte exception records.'''
    cdef frit_native_crypto_aes128_key aes
    cdef int offset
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
    with nogil:
        frit_native_crypto_aes128_expand(&aes, key_data)
        _reconstruct(&aes, group, data, overrides, exception_size, sectors, destination)
    free(group)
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
    if start < 0 or start > end:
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
        frit_native_crypto_sha1(source, <size_t>end, digest)
    if memcmp(digest, source + end, _DIGEST_BYTES):
        raise DecodeError('WIA PURGE data SHA-1 mismatch')

    result = PyBytes_FromStringAndSize(NULL, expected_size)
    destination = <unsigned char*>PyBytes_AsString(result)
    with nogil:
        _purge(source, start, end, expected_size, destination)
    return result


cdef void _decrypt_sectors(
    const frit_native_crypto_aes128_key* key, const unsigned char* data, Py_ssize_t sectors, unsigned char* output,
) noexcept nogil:
    cdef unsigned char iv[_IV_BYTES]
    cdef Py_ssize_t i

    for i in range(sectors):
        memcpy(iv, data + i * _SECTOR_BYTES + _IV_OFFSET, _IV_BYTES)
        frit_native_crypto_aes128_cbc_decrypt(key, iv, data + i * _SECTOR_BYTES + _HEADER_BYTES, output + i * _PAYLOAD_BYTES, _PAYLOAD_BYTES)


def decrypt_wii_sectors(bytes key not None, bytes data not None):
    '''Decrypt the data of consecutive encrypted Wii sectors with the IVs stored in their hash headers.'''
    cdef frit_native_crypto_aes128_key aes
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
    with nogil:
        frit_native_crypto_aes128_expand(&aes, key_data)
        _decrypt_sectors(&aes, source, sectors, destination)
    return result


cdef void _decrypt_blocks(
    const frit_native_crypto_aes128_key* key, const unsigned char* data, Py_ssize_t blocks, unsigned long long first, unsigned char* output,
) noexcept nogil:
    cdef unsigned char iv[_IV_BYTES]
    cdef unsigned long long index
    cdef Py_ssize_t i
    cdef int j

    for i in range(blocks):
        index = first + <unsigned long long>i
        memset(iv, 0, _IV_BYTES)
        for j in range(8):
            iv[_IV_BYTES - 1 - j] = <unsigned char>(index >> (8 * j))
        frit_native_crypto_aes128_cbc_decrypt(key, iv, data + i * _SECTOR_BYTES, output + i * _SECTOR_BYTES, _SECTOR_BYTES)


def decrypt_nfs_blocks(bytes key not None, bytes data not None, unsigned long long first_block):
    '''Decrypt consecutive NFS blocks, using the big endian index of each block on the disc as its IV.'''
    cdef frit_native_crypto_aes128_key aes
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
    with nogil:
        frit_native_crypto_aes128_expand(&aes, key_data)
        _decrypt_blocks(&aes, source, blocks, first_block, destination)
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
cdef void _deconstruct(
    const frit_native_crypto_aes128_key* key, _HashGroup* group, const unsigned char* data, int sectors, unsigned char* payload_out,
    unsigned char* exc_out, Py_ssize_t* exc_count_out,
) noexcept nogil:
    cdef unsigned char iv[_IV_BYTES]
    cdef const unsigned char* sector
    cdef Py_ssize_t exc_count = 0
    cdef int i, j, off

    for i in range(sectors):
        sector = data + i * _SECTOR_BYTES
        memset(iv, 0, _IV_BYTES)
        frit_native_crypto_aes128_cbc_decrypt(key, iv, sector, group.headers[i], _HEADER_BYTES)
        memcpy(iv, sector + _IV_OFFSET, _IV_BYTES)
        frit_native_crypto_aes128_cbc_decrypt(key, iv, sector + _HEADER_BYTES, payload_out + i * _PAYLOAD_BYTES, _PAYLOAD_BYTES)

    _hash_group(group, payload_out, sectors)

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


def deconstruct_wii_sectors(bytes key not None, bytes data not None):
    '''Decrypt a Wii hash group and return `(decrypted_payload, packed_exceptions)`.'''
    cdef frit_native_crypto_aes128_key aes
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

    with nogil:
        frit_native_crypto_aes128_expand(&aes, key_data)
        _deconstruct(&aes, group, source, sectors, payload_dest, exc_buf, &exc_count)
    free(group)

    exc_result = PyBytes_FromStringAndSize(<const char*>exc_buf, exc_count * _EXCEPT_RECORD_BYTES)
    free(exc_buf)
    return payload_result, exc_result
