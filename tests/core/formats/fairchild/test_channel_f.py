# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Channel F dumps are raw cartridge ROMs that the BIOS checks for a single marker byte.

   Mapping of the cartridge at $0800 after the BIOS, and the check of the BIOS for $55 in its first byte before
   it passes control to $0802:
   https://channelf.se/veswiki/index.php?title=Main_Page
   https://github.com/mamedev/mame/blob/master/src/mame/fairchild/channelf.cpp

   Encoding of the F8 PI ($28) and JMP ($29) instructions, which are followed by a big-endian address:
   https://channelf.se/veswiki/index.php?title=Opcode

   The number of call and jump instructions and the range of their targets are not documented properties of the
   format, so their tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html

   Videocart images are instead a file header holding the name and hardware type of a cartridge, followed by packets.

   Layout of the file header and the packets, the hardware types, and the chip types, of which the README takes
   precedence over the converter where they disagree; packets without data are additionally allowed to declare a
   length that includes the size of their memory region, as the converter writes them that way:
   https://github.com/ZX-80/Videocart-Image-Format/blob/main/README.md
   https://github.com/ZX-80/Videocart-Image-Format/blob/main/converter/bin2chf.py

   Both formats use the `.chf` extension, so the compound format selects between them by their file headers.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.fairchild',
    'frit.core.registry',
    'frit.core.types.format',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.fairchild import FAIRCHILD_CHANNEL_F, ChannelF, Videocart, VideocartHeader
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _build_rom(*, marker: int = 0x55, calls: int = 16, target: int = 0x0900, opcode: int = 0x28, size: int = 0x800) -> bytes:
    '''Build a synthetic dump with `calls` copies of an instruction with the given opcode and target.'''
    data = bytearray(b'\x2b') * size  # NOP
    data[0] = marker
    data[2:2 + 3 * calls] = (bytes((opcode,)) + target.to_bytes(2, 'big')) * calls

    return bytes(data)


@pytest.mark.parametrize('ext', ('.chf', '.bin'))
@pytest.mark.parametrize('opcode, target', (
    (0x28, 0x00d0),  # PI to a routine of the BIOS
    (0x28, 0x0900),  # PI to a routine of the cartridge
    (0x29, 0x0802),  # JMP to the start of the cartridge
    (0x29, 0x1fff),  # JMP to the highest target that is counted
))
def test_heuristic(ext: str, opcode: int, target: int, tmp_path: Path) -> None:
    '''Dumps starting with the marker byte that call or jump within the BIOS and cartridge MUST be heuristic matches.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(opcode=opcode, target=target))
    assert ChannelF.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ChannelF,)
    rom = ChannelF(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('marker, calls, target, opcode', (
    (0x54, 16, 0x0900, 0x28),  # wrong marker byte
    (0x00, 16, 0x0900, 0x28),  # no marker byte
    (0x55, 15, 0x0900, 0x28),  # too few instructions
    (0x55, 0, 0x0900, 0x28),  # no instructions
    (0x55, 16, 0x2000, 0x28),  # targets above the counted range
    (0x55, 16, 0x0900, 0x2a),  # DCI, which loads an address instead of calling it
))
def test_heuristic_rejected(marker: int, calls: int, target: int, opcode: int, tmp_path: Path) -> None:
    '''Dumps failing any heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_rom(marker=marker, calls=calls, target=target, opcode=opcode))
    assert ChannelF.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(ChannelF(path), ChannelF)


@pytest.mark.parametrize('size, expected', (
    (0x3ff, False),
    (0x400, True),
    (0x800, True),
    (0x1800, True),
    (0xf800, True),
    (0xf801, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST be at least 1 KiB and fit between $0800 and the end of the address space.'''
    assert (size in ChannelF.META.file_size) is expected


_HEADER_NAME: Final = VideocartHeader.META.name
_ROM: Final = bytes((0x55, 0x2b)) + bytes(index * 7 % 251 for index in range(0x7fe))


def _packet(chip: int, address: int, size: int, data: bytes = b'', *, bank: int = 0, length: int | None = None) -> bytes:
    '''Build a packet, zero-padding its data to a multiple of 16 bytes and computing its length unless given.'''
    data += bytes(-len(data) % 0x10)
    length = 0x10 + len(data) if length is None else length

    return b'CHIP' + length.to_bytes(4, 'little') + b''.join(map(lambda x: x.to_bytes(2, 'little'), (chip, bank, address, size))) + data


_ROM_PACKET: Final = _packet(0, 0x0800, len(_ROM), _ROM)


def _build_image(
    *,
    signature: bytes = b'CHANNEL F       ',
    version: int = 0x0100,
    hardware: int = 3,
    name: bytes = b'3D MONSTER MAZE',
    name_length: int | None = None,
    header_length: int | None = None,
    extra: bytes = b'',
    packets: tuple[bytes, ...] = (_ROM_PACKET, _packet(1, 0x2800, 0x800)),
) -> bytes:
    '''Build a synthetic image, computing the name and header lengths unless given.'''
    header = signature + bytes(4) + version.to_bytes(2, 'little') + hardware.to_bytes(2, 'little') + bytes(8)
    header += bytes((len(name) if name_length is None else name_length,)) + name + extra
    header += bytes(-len(header) % 0x10)
    length = len(header) if header_length is None else header_length

    return header[:0x10] + length.to_bytes(4, 'little') + header[0x14:] + b''.join(packets)


def test_header_fields() -> None:
    '''Every field MUST be read from its offset in the file header.'''
    image = _build_image()
    header = VideocartHeader(BytesIO(image))
    assert len(header.raw) == 0x21
    assert header['Header Length'].value == 0x30
    assert header['Format Version'].value == '1.00'
    assert header['Hardware Type'].value == 'ROM+RAM (With 3853)'
    assert header['Name'].value == '3D MONSTER MAZE'
    assert header['Packets'].value == ['ROM at $0800, 0x800 bytes, bank 0', 'RAM at $2800, 0x800 bytes, bank 0']
    assert all(map(lambda x: header[x].valid, header))


@pytest.mark.parametrize('hardware, expected', (
    (0, 'Videocart'),
    (1, 'Videocart 10 (Maze)'),
    (2, 'Videocart 18 (Hangman)'),
    (3, 'ROM+RAM (With 3853)'),
    (4, 'SABA Videoplay 20'),
    (5, 'Flashcart'),
))
def test_hardware_types(hardware: int, expected: str) -> None:
    '''Hardware types MUST be named as in the README.'''
    assert VideocartHeader(BytesIO(_build_image(hardware=hardware)))['Hardware Type'].value == expected


@pytest.mark.parametrize('name, extra', ((b'', b''), ('Café'.encode(), b''), (b'N' * 0xff, b''), (b'Game', b'extra data' * 4)))
def test_names(name: bytes, extra: bytes, tmp_path: Path) -> None:
    '''Names of any length MUST be decoded as UTF-8, and extra data in the file header MUST be ignored.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_image(name=name, extra=extra))
    assert Videocart.file_match(path) == FormatMatch.FULL_MATCH
    assert Videocart(path).headers[_HEADER_NAME]['Name'].value == name.decode()


@pytest.mark.parametrize('ext, expected', (('.chf', FormatMatch.FULL_MATCH), ('.bin', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('packets', (
    (_ROM_PACKET,),
    (_ROM_PACKET, _packet(1, 0x2800, 0x800)),
    (_ROM_PACKET, _packet(1, 0x2800, 0x800, length=0x810), _packet(0, 0x3000, 4, b'more')),  # bin2chf RAM packet length
    (_packet(0, 0x0800, 0x7ff, _ROM[:0x7ff]), _packet(2, 0x3800, 4, b'LED!'), _packet(3, 0xfff0, 0x10, bytes(0x10), bank=1)),
    (_packet(1, 0x2800, 0),),
))
def test_detection(ext: str, expected: FormatMatch, packets: tuple[bytes, ...], tmp_path: Path) -> None:
    '''Images MUST be detected by their file header, with any valid sequence of packets.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_image(packets=packets))
    assert Videocart.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (Videocart,)
    rom = Videocart(path)
    assert rom.headers[_HEADER_NAME]['Packets'].valid is True
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


def test_not_raw_dump(tmp_path: Path) -> None:
    '''Images MUST NOT be matched as raw cartridge dumps beyond their extension.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_image())
    assert ChannelF.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('signature', (b'CHANNEL F\0\0\0\0\0\0\0', b'channel f       ', b'CHANNEL G       '))
def test_bad_signature(signature: bytes, tmp_path: Path) -> None:
    '''Files without the space-padded signature MUST NOT match.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_image(signature=signature))
    assert Videocart.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_too_small() -> None:
    '''Files too small to hold the aligned fixed part of the file header MUST NOT match.'''
    assert 0x2f not in Videocart.META.file_size
    assert 0x30 in Videocart.META.file_size


@pytest.mark.parametrize('image, entry, value', (
    (_build_image(version=0x0200), 'Format Version', '2.00'),
    (_build_image(version=0x0001), 'Format Version', '0.01'),
    (_build_image(hardware=6), 'Hardware Type', 'Unknown (0x0006)'),
    (_build_image(name=b'Caf\xe9'), 'Name', 'Caf�'),
    (_build_image(header_length=0x31), 'Header Length', 0x31),
    (_build_image(header_length=0x20), 'Header Length', 0x20),
    (_build_image(header_length=0x1000), 'Header Length', 0x1000),
    (_build_image(packets=()), 'Packets', []),
    (_build_image(packets=(b'CHIP',)), 'Packets', []),
    (_build_image(packets=(b'CHOP' + _ROM_PACKET[4:],)), 'Packets', []),
    (_build_image(packets=(_packet(4, 0x0800, 0),)), 'Packets', []),
    (_build_image(packets=(_packet(0, 0x0800, 0x800, _ROM, length=0x10),)), 'Packets', ['ROM at $0800, 0x800 bytes, bank 0']),
    (_build_image(packets=(_packet(1, 0x2800, 0x800, length=0x20),)), 'Packets', ['RAM at $2800, 0x800 bytes, bank 0']),
    (_build_image(packets=(_packet(1, 0xf800, 0x900),)), 'Packets', ['RAM at $F800, 0x900 bytes, bank 0']),
    (_build_image(packets=(_ROM_PACKET[:-1],)), 'Packets', ['ROM at $0800, 0x800 bytes, bank 0']),
))
def test_partial_match(image: bytes, entry: str, value: object, tmp_path: Path) -> None:
    '''Unknown major versions or hardware types, and invalid names, header lengths, or packets MUST only be partial matches.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(image)
    assert Videocart.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    data = Videocart(path).headers[_HEADER_NAME][entry]
    assert data.value == value
    assert data.valid is False


def test_truncated_name(tmp_path: Path) -> None:
    '''A name extending past the end of the file MUST be invalid.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_image(name=b'', name_length=0x20, header_length=0x30, packets=()))
    header = Videocart(path).headers[_HEADER_NAME]
    assert header['Name'].valid is False
    assert header['Header Length'].valid is False
    assert header['Packets'].valid is False


def test_compound_videocart(tmp_path: Path) -> None:
    '''The compound format MUST select the Videocart format for images with a file header.'''
    path = tmp_path / 'game.chf'
    path.write_bytes(_build_image())
    assert FAIRCHILD_CHANNEL_F.file_match(path) == FormatMatch.FULL_MATCH
    assert type(FAIRCHILD_CHANNEL_F(path)) is Videocart


@pytest.mark.parametrize('ext', ('.chf', '.bin'))
def test_compound_raw(ext: str, tmp_path: Path) -> None:
    '''The compound format MUST select the raw format for dumps without a file header.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom())
    assert FAIRCHILD_CHANNEL_F.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert type(FAIRCHILD_CHANNEL_F(path)) is ChannelF


def test_compound_registry() -> None:
    '''The compound format MUST be registered under its ID and aliases, and cover the extensions of both formats.'''
    for alias in ('fairchild-channel-f', 'channel-f', 'chf'):
        assert FORMAT_REGISTRY[alias] is FAIRCHILD_CHANNEL_F

    assert FAIRCHILD_CHANNEL_F.META.file_extensions == frozenset({'.chf', '.bin'})
