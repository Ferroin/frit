# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''FLAC decoding and encoding for CHD hunks using the system libFLAC through ctypes.

   This mirrors MAME's own FLAC handling: the synthesized stream header is
   followed by the hunk's frames, frames are decoded one at a time until
   the hunk is complete, and libFLAC reports the position just past the
   last decoded frame. libFLAC verifies frame CRCs, and any error it
   reports is treated as corrupt data.

   Encoding uses libFLAC's highest compression level with the fixed block
   size MAME uses for the hunk, and keeps only the frames libFLAC writes,
   dropping the stream header and metadata, as MAME does.

   `load()` locates and loads the library, raising OSError if it is
   unavailable.
'''

import ctypes

from functools import cache
from typing import TYPE_CHECKING
lazy import sys

lazy from array import array
lazy from ctypes.util import find_library

lazy from ._flac import STREAM_HEADER, block_size, encode as python_encode

if TYPE_CHECKING:
    from typing import Final, Self

NAME: Final = 'libFLAC'

# FLAC__StreamDecoderReadStatus, FLAC__StreamDecoderWriteStatus, and FLAC__StreamDecoderState values.
_READ_CONTINUE: Final = 0
_READ_END_OF_STREAM: Final = 1
_READ_ABORT: Final = 2
_WRITE_CONTINUE: Final = 0
_WRITE_ABORT: Final = 1
_STATE_END_OF_STREAM: Final = 4

_SizePointer: Final = ctypes.POINTER(ctypes.c_size_t)
_ReadCallback: Final = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_char), _SizePointer, ctypes.c_void_p)
_TellCallback: Final = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p)
_WriteCallback: Final = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_int32)), ctypes.c_void_p,
)
_ErrorCallback: Final = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
_EncoderWriteCallback: Final = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_char), ctypes.c_size_t, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
)

# FLAC__StreamEncoderWriteStatus value, and the libFLAC compression level used for encoding.
_ENCODER_WRITE_OK: Final = 0
_COMPRESSION_LEVEL: Final = 8
_MIN_BLOCK_SIZE: Final = 16


class _FrameHeader(ctypes.Structure):
    '''The leading members of FLAC__FrameHeader.'''
    __slots__ = ()
    _fields_ = (
        ('blocksize', ctypes.c_uint),
        ('sample_rate', ctypes.c_uint),
        ('channels', ctypes.c_uint),
    )


@cache
def load() -> ctypes.CDLL:
    '''Load libFLAC and declare the functions used, raising OSError if it is unavailable.'''
    path = find_library('FLAC')
    if path is None:
        raise OSError('libFLAC not found')
    library = ctypes.CDLL(path)
    pointer = ctypes.c_void_p
    signatures = {
        'FLAC__stream_decoder_new': (pointer, ()),
        'FLAC__stream_decoder_delete': (None, (pointer,)),
        'FLAC__stream_decoder_init_stream': (ctypes.c_int, (pointer,) * 10),
        'FLAC__stream_decoder_process_single': (ctypes.c_int, (pointer,)),
        'FLAC__stream_decoder_get_state': (ctypes.c_int, (pointer,)),
        'FLAC__stream_decoder_get_decode_position': (ctypes.c_int, (pointer, ctypes.POINTER(ctypes.c_uint64))),
        'FLAC__stream_decoder_finish': (ctypes.c_int, (pointer,)),
        'FLAC__stream_encoder_new': (pointer, ()),
        'FLAC__stream_encoder_delete': (None, (pointer,)),
        'FLAC__stream_encoder_set_channels': (ctypes.c_int, (pointer, ctypes.c_uint)),
        'FLAC__stream_encoder_set_bits_per_sample': (ctypes.c_int, (pointer, ctypes.c_uint)),
        'FLAC__stream_encoder_set_sample_rate': (ctypes.c_int, (pointer, ctypes.c_uint)),
        'FLAC__stream_encoder_set_compression_level': (ctypes.c_int, (pointer, ctypes.c_uint)),
        'FLAC__stream_encoder_set_blocksize': (ctypes.c_int, (pointer, ctypes.c_uint)),
        'FLAC__stream_encoder_init_stream': (ctypes.c_int, (pointer,) * 6),
        'FLAC__stream_encoder_process_interleaved': (ctypes.c_int, (pointer, ctypes.POINTER(ctypes.c_int32), ctypes.c_uint)),
        'FLAC__stream_encoder_finish': (ctypes.c_int, (pointer,)),
    }
    for name, (restype, argtypes) in signatures.items():
        function = getattr(library, name)
        function.restype = restype
        function.argtypes = argtypes
    return library


class _Decoder:
    '''State for decoding the frames of one hunk.'''
    __slots__ = ('_stream', '_position', '_chunks', '_samples', '_error')

    def __init__(self: Self, data: bytes) -> None:
        self._stream = STREAM_HEADER + data
        self._position = 0
        self._chunks: list[bytes] = []
        self._samples = 0
        self._error: str | None = None

    def read(self: Self, _decoder: int | None, buffer: ctypes._Pointer[ctypes.c_char], size: ctypes._Pointer[ctypes.c_size_t],
             _client: int | None) -> int:
        count = min(size[0], len(self._stream) - self._position)
        if count <= 0:
            size[0] = 0
            return _READ_END_OF_STREAM
        ctypes.memmove(buffer, self._stream[self._position:self._position + count], count)
        self._position += count
        size[0] = count
        return _READ_CONTINUE

    def tell(self: Self, _decoder: int | None, offset: ctypes._Pointer[ctypes.c_uint64], _client: int | None) -> int:
        offset[0] = self._position
        return 0

    def write(self: Self, _decoder: int | None, frame: int | None,
              buffers: ctypes._Pointer[ctypes._Pointer[ctypes.c_int32]], _client: int | None) -> int:
        header = _FrameHeader.from_address(frame or 0)
        if header.channels != 2:
            self._error = 'CHD FLAC data must be stereo'
            return _WRITE_ABORT
        count = header.blocksize
        interleaved = array('i', bytes(count * 8))
        interleaved[0::2] = array('i', ctypes.string_at(buffers[0], count * 4))
        interleaved[1::2] = array('i', ctypes.string_at(buffers[1], count * 4))
        try:
            self._chunks.append(array('h', interleaved).tobytes())
        except OverflowError:
            self._error = 'FLAC samples exceed 16 bits'
            return _WRITE_ABORT
        self._samples += count
        return _WRITE_CONTINUE

    def error(self: Self, _decoder: int | None, status: int, _client: int | None) -> None:
        self._error = f'libFLAC decoder error {status}'

    def run(self: Self, library: ctypes.CDLL, samples: int) -> tuple[bytes, int]:
        callbacks = (_ReadCallback(self.read), _TellCallback(self.tell), _WriteCallback(self.write), _ErrorCallback(self.error))
        decoder = library.FLAC__stream_decoder_new()
        if not decoder:
            raise MemoryError('Unable to allocate a libFLAC decoder')
        try:
            if library.FLAC__stream_decoder_init_stream(decoder, callbacks[0], None, callbacks[1], None, None, callbacks[2], None,
                                                        callbacks[3], None):
                raise ValueError('Unable to initialize libFLAC decoder')
            while self._samples < samples and self._error is None:
                if not library.FLAC__stream_decoder_process_single(decoder):
                    break
                if library.FLAC__stream_decoder_get_state(decoder) == _STATE_END_OF_STREAM:
                    break
            if self._error is not None:
                raise ValueError(f'Corrupt FLAC data: {self._error}')
            if self._samples != samples:
                raise ValueError('FLAC data does not match hunk size')
            position = ctypes.c_uint64()
            if not library.FLAC__stream_decoder_get_decode_position(decoder, ctypes.byref(position)):
                raise ValueError('Unable to determine libFLAC decode position')
            return b''.join(self._chunks), position.value - len(STREAM_HEADER)
        finally:
            library.FLAC__stream_decoder_finish(decoder)
            library.FLAC__stream_decoder_delete(decoder)


def decode(data: bytes, samples: int, *, big_endian: bool) -> tuple[bytes, int]:
    '''Decode `samples` interleaved 16-bit stereo sample pairs.

       Returns the PCM data and the number of bytes used by the FLAC frames.'''
    pcm, consumed = _Decoder(data).run(load(), samples)
    if big_endian != (sys.byteorder == 'big'):
        swapped = array('h', pcm)
        swapped.byteswap()
        pcm = swapped.tobytes()
    return pcm, consumed


class _Encoder:
    '''State for encoding the frames of one hunk.'''
    __slots__ = ('_frames',)

    def __init__(self: Self) -> None:
        self._frames: list[bytes] = []

    def write(self: Self, _encoder: int | None, buffer: ctypes._Pointer[ctypes.c_char], size: int, samples: int, _frame: int,
              _client: int | None) -> int:
        # Writes without samples are the stream header and metadata, which CHD does not store.
        if samples:
            self._frames.append(ctypes.string_at(buffer, size))
        return _ENCODER_WRITE_OK

    def run(self: Self, library: ctypes.CDLL, pcm: array[int], block: int) -> bytes:
        callback = _EncoderWriteCallback(self.write)
        encoder = library.FLAC__stream_encoder_new()
        if not encoder:
            raise MemoryError('Unable to allocate a libFLAC encoder')
        try:
            # The compression level resets the block size, so it is set first.
            settings = (
                (library.FLAC__stream_encoder_set_channels, 2),
                (library.FLAC__stream_encoder_set_bits_per_sample, 16),
                (library.FLAC__stream_encoder_set_sample_rate, 44_100),
                (library.FLAC__stream_encoder_set_compression_level, _COMPRESSION_LEVEL),
                (library.FLAC__stream_encoder_set_blocksize, block),
            )
            if not all(setter(encoder, value) for setter, value in settings):
                raise ValueError('Unable to configure libFLAC encoder')
            if library.FLAC__stream_encoder_init_stream(encoder, callback, None, None, None, None):
                raise ValueError('Unable to initialize libFLAC encoder')
            samples = (ctypes.c_int32 * len(pcm)).from_buffer(pcm)
            if not library.FLAC__stream_encoder_process_interleaved(encoder, samples, len(pcm) // 2):
                raise ValueError('libFLAC failed to encode FLAC data')
            if not library.FLAC__stream_encoder_finish(encoder):
                raise ValueError('libFLAC failed to finish encoding FLAC data')
            return b''.join(self._frames)
        finally:
            library.FLAC__stream_encoder_delete(encoder)


def encode(data: bytes, *, big_endian: bool, block_limit: int = 2048) -> bytes:
    '''Encode 16-bit stereo PCM `data` as bare FLAC frames, as stored in CHD hunks.

       Frames use the block size given by frit.core.rom.optical.chd._flac.block_size() with `block_limit`, which
       MAME requires. libFLAC cannot use blocks of fewer than 16 samples, so those hunks are encoded by the pure
       Python encoder instead.'''
    if len(data) % 4:
        raise ValueError('FLAC PCM data must be a whole number of 16-bit stereo samples')
    if not data:
        return b''
    samples = array('h', data)
    if big_endian != (sys.byteorder == 'big'):
        samples.byteswap()
    pcm = array('i', samples)
    block = block_size(len(pcm) // 2, block_limit)
    if block < _MIN_BLOCK_SIZE:
        return python_encode(data, big_endian=big_endian, block_limit=block_limit)
    return _Encoder().run(load(), pcm, block)
