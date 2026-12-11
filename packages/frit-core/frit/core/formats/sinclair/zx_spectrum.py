# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Sinclair ZX Spectrum disks, tapes, and snapshots.'''

from functools import partial, reduce
from operator import xor
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from . import _disks, _filesystems, _idedos, _sectors, _snapshots, _tapes
from ._image import read
from .._platform import Platform
from ...file import open_file
from ...file.patch import DEFAULT_LIMITS
from ...rom.base import ROM, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.magnetic import MagneticMedia
from ...types.format import PRIORITY_EXTENSION, PRIORITY_HEURISTIC, FormatMatch
from ...util import new_output, preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch, PatchLimits
    from ...rom.base import ROMFSImage
    from ...types.file import ROBinary
    from ...types.info import InfoDict


class _ImageReader(Protocol):
    def __call__(self: Self, source: ROBinary, size: int, /) -> InfoDict: ...


def _aliases(suffix: str) -> frozenset[str]:
    return frozenset({f'zx-spectrum-{suffix}', f'spectrum-{suffix}'})


class _FilesystemReader(Protocol):
    def __call__(self: Self, source: ROBinary, /) -> ROMFSImage | tuple[ROMFSImage, ...]: ...


class _SpectrumImage(FlatROM, base=True):
    '''Read Spectrum image metadata while preserving the original dump as its hash input.'''

    __slots__ = ('_image_info',)

    _reader: ClassVar[_ImageReader]
    _signatures: ClassVar[tuple[tuple[int, bytes], ...]] = ()
    _extension_only: ClassVar[bool] = False
    _filesystem_reader: ClassVar[_FilesystemReader | None] = None

    def __init_subclass__(cls: type[_SpectrumImage], **kwargs: Any) -> None:
        super().__init_subclass__(ra_hash=RAFullMD5, lr_crc=LibRetroCRC, **kwargs)

    @classmethod
    def _inspect(cls: type[_SpectrumImage], source: ROBinary) -> InfoDict:
        size = source.seek(0, 2)
        if size not in cls.META.file_size:
            raise ValueError('Invalid ZX Spectrum image size')
        source.seek(0)
        return cls._reader(source, size)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self['patched']
        with preserve_stream_position(source):
            self._image_info = self._inspect(source)
            if (reader := self._filesystem_reader) is not None:
                try:
                    mounted = reader(source)
                except ValueError:
                    pass
                else:
                    for index, volume in enumerate(mounted if isinstance(mounted, tuple) else (mounted,)):
                        self._parts[f'fs{index}'] = volume

    @property
    def info(self: Self) -> InfoDict:
        return super().info | self._image_info

    @classmethod
    def _match_format(
        cls: type[_SpectrumImage],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        # The base ROM check handles archive members and extensions. The Spectrum
        # readers validate complete record framing, which can run beyond a flat header.
        extension = super(FlatROM, cls)._match_format(
            file, *args, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions, **kwargs,
        )
        if extension < FormatMatch.NO_MATCH or (extension == FormatMatch.NO_MATCH and not cls._signatures):
            return extension
        if isinstance(file, Path):
            file = open_file(
                file, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
                skip_container_formats=skip_container_formats, patch_limits=patch_limits,
            )
        source = file.file
        with preserve_stream_position(source):
            if source.seek(0, 2) not in cls.META.file_size:
                return FormatMatch.INVALID
            if cls._signatures:
                for offset, signature in cls._signatures:
                    source.seek(offset)
                    if source.read(len(signature)) == signature:
                        break
                else:
                    return FormatMatch.NO_MATCH if extension == FormatMatch.NO_MATCH else FormatMatch.BAD_STRUCTURE
            try:
                cls._inspect(source)
            except ValueError:
                return FormatMatch.BAD_STRUCTURE
        if cls._signatures:
            return FormatMatch.FULL_MATCH if extension != FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH
        return FormatMatch.EXTENSION_MATCH if cls._extension_only else FormatMatch.HEURISTIC_MATCH


def _convert_tape(source: ROM, target: Path, *, variant: str) -> None:
    '''Convert standard Spectrum tape blocks between TAP, SPC, STA and LTP.'''
    data = source['patched']
    original = source.META.id.removeprefix('sinclair-zx-spectrum-')
    with new_output(target) as output, preserve_stream_position(data):
        data.seek(0)
        for block in _tapes.tap_blocks(data, data.size, original):
            length = len(block) if variant == 'tap' else len(block) - 2
            if length > 0xffff:
                raise ValueError('Spectrum tape block is too large for TAP')
            if variant == 'sta':
                if reduce(xor, block, 0):
                    raise ValueError('STA cannot preserve invalid tape parity')
                block = block[:-1]
            elif variant == 'spc':
                block = block[:-1] + bytes((block[-1] ^ block[0],))
            output.write(length.to_bytes(2, 'little'))
            output.write(block)


def _tape_converter(variant: str) -> ROMConverter:
    return ROMConverter({
        f'sinclair-zx-spectrum-{original}': partial(_convert_tape, variant=variant)
        for original in ('tap', 'spc', 'sta', 'ltp') if original != variant
    })


def _reorder_tracks(source: ROM, target: Path) -> None:
    '''Translate between alternating and sequential +D/DISCiPLE track order.'''
    data = source['patched']
    to_sequential = source.META.id == 'sinclair-zx-spectrum-mgt'
    with new_output(target) as output, preserve_stream_position(data):
        for index in range(160):
            if to_sequential:
                track = 2 * (index % 80) + index // 80
            else:
                track = 80 * (index % 2) + index // 2
            data.seek(track * 5120)
            output.write(read(data, 5120))


class SCL(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Beta 128 / TR-DOS Disk Image (SCL)',
    id='sinclair-zx-spectrum-scl',
    aliases=_aliases('scl'),
    file_extensions=frozenset({'.scl'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=13),
):
    '''Sinclair ZX Spectrum beta 128 / tr-dos disk image in SCL format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.scl)
    _filesystem_reader = staticmethod(_filesystems.scl)
    _signatures = ((0, b'SINCLAIR'),)


class TRD(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Beta 128 / TR-DOS Disk Image (TRD)',
    id='sinclair-zx-spectrum-trd',
    aliases=_aliases('trd'),
    file_extensions=frozenset({'.trd'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=2304, maximum=655360),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum beta 128 / tr-dos disk image in TRD format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.trd)
    _filesystem_reader = staticmethod(_filesystems.trd)


class MGT(
    _SpectrumImage,
    name='Sinclair ZX Spectrum +D / DISCiPLE Disk Image (MGT)',
    id='sinclair-zx-spectrum-mgt',
    aliases=_aliases('mgt'),
    file_extensions=frozenset({'.mgt'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=819200, maximum=819200),
    priority=PRIORITY_EXTENSION,
    converter=ROMConverter({'sinclair-zx-spectrum-img': _reorder_tracks}),
):
    '''Sinclair ZX Spectrum +d / disciple disk image in MGT format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.mgt)
    _filesystem_reader = staticmethod(_filesystems.mgt)
    _extension_only = True


class IMG(
    _SpectrumImage,
    name='Sinclair ZX Spectrum +D / DISCiPLE Disk Image (IMG)',
    id='sinclair-zx-spectrum-img',
    aliases=_aliases('img'),
    file_extensions=frozenset({'.img'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=819200, maximum=819200),
    priority=PRIORITY_EXTENSION,
    converter=ROMConverter({'sinclair-zx-spectrum-mgt': _reorder_tracks}),
):
    '''Sinclair ZX Spectrum +d / disciple disk image in IMG format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.img)
    _filesystem_reader = staticmethod(partial(_filesystems.mgt, sequential=True))
    _extension_only = True


class OPD(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Opus Discovery Disk Image (OPD)',
    id='sinclair-zx-spectrum-opd',
    aliases=_aliases('opd'),
    file_extensions=frozenset({'.opd', '.opu'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=184320, maximum=368640),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum opus discovery disk image in OPD format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.opd)
    _filesystem_reader = staticmethod(_filesystems.opus)
    _extension_only = True


class D40(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Didaktik Disk Image (D40)',
    id='sinclair-zx-spectrum-d40',
    aliases=_aliases('d40'),
    file_extensions=frozenset({'.d40'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=368640, maximum=368640),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum didaktik disk image in D40 format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.d40)
    _filesystem_reader = staticmethod(_filesystems.mdos)
    _extension_only = True


class D80(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Didaktik Disk Image (D80)',
    id='sinclair-zx-spectrum-d80',
    aliases=_aliases('d80'),
    file_extensions=frozenset({'.d80'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=737280, maximum=737280),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum didaktik disk image in D80 format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.d80)
    _filesystem_reader = staticmethod(_filesystems.mdos)
    _extension_only = True


class FDI(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Disk Image (FDI)',
    id='sinclair-zx-spectrum-fdi',
    aliases=_aliases('fdi'),
    file_extensions=frozenset({'.fdi'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=21),
):
    '''Sinclair ZX Spectrum disk image in FDI format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.fdi)
    _filesystem_reader = staticmethod(_sectors.fdi)
    _signatures = ((0, b'FDI'),)


class UDI(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Disk Image (UDI)',
    id='sinclair-zx-spectrum-udi',
    aliases=_aliases('udi'),
    file_extensions=frozenset({'.udi'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=23),
):
    '''Sinclair ZX Spectrum disk image in UDI format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.udi)
    _filesystem_reader = staticmethod(_sectors.udi)
    _signatures = ((0, b'UDI!'),)


class SAD(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Disk Image (SAD)',
    id='sinclair-zx-spectrum-sad',
    aliases=_aliases('sad'),
    file_extensions=frozenset({'.sad'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=86),
):
    '''Sinclair ZX Spectrum disk image in SAD format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.sad)
    _filesystem_reader = staticmethod(_filesystems.sad)
    _signatures = ((0, _disks.SAD_MAGIC),)


class TD0(
    _SpectrumImage,
    name='Sinclair ZX Spectrum TeleDisk Disk Image (TD0)',
    id='sinclair-zx-spectrum-td0',
    aliases=_aliases('td0'),
    file_extensions=frozenset({'.td0'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=13),
):
    '''Sinclair ZX Spectrum teledisk disk image in TD0 format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.td0)
    _filesystem_reader = staticmethod(_sectors.td0)
    _signatures = ((0, b'TD'), (0, b'td'))


class HDF(
    _SpectrumImage,
    name='Sinclair ZX Spectrum IDE Hard Disk Image (HDF)',
    id='sinclair-zx-spectrum-hdf',
    aliases=_aliases('hdf'),
    file_extensions=frozenset({'.hdf'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.HARD_DISK,),
    file_size=FileSizeConstraint(minimum=128),
):
    '''Sinclair ZX Spectrum ide hard disk image in HDF format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.hdf)
    _filesystem_reader = staticmethod(_idedos.hdf)
    _signatures = ((0, _disks.HDF_MAGIC),)


class MDR(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Microdrive Cartridge Image (MDR)',
    id='sinclair-zx-spectrum-mdr',
    aliases=_aliases('mdr'),
    file_extensions=frozenset({'.mdr'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Microdrive Cartridge',),
    file_size=FileSizeConstraint(minimum=5430, maximum=137924),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum microdrive cartridge image in MDR format.'''

    __slots__ = ()
    _reader = staticmethod(_disks.mdr)
    _filesystem_reader = staticmethod(_filesystems.mdr)
    _extension_only = True


class TAP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (TAP)',
    id='sinclair-zx-spectrum-tap',
    aliases=_aliases('tap'),
    file_extensions=frozenset({'.tap'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=4),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('tap'),
):
    '''Sinclair ZX Spectrum cassette image in TAP format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.tap)


class WarajevoTAP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (Warajevo TAP)',
    id='sinclair-zx-spectrum-warajevo-tap',
    aliases=_aliases('warajevo-tap'),
    file_extensions=frozenset({'.tap'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=12),
):
    '''Sinclair ZX Spectrum cassette image in WarajevoTAP format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.warajevo)
    _signatures = ((8, b'\xff' * 4),)


class TZX(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (TZX)',
    id='sinclair-zx-spectrum-tzx',
    aliases=_aliases('tzx'),
    file_extensions=frozenset({'.tzx'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=10),
):
    '''Sinclair ZX Spectrum cassette image in TZX format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.tzx)
    _signatures = ((0, _tapes.TZX_MAGIC),)


class PZX(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (PZX)',
    id='sinclair-zx-spectrum-pzx',
    aliases=_aliases('pzx'),
    file_extensions=frozenset({'.pzx'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=10),
):
    '''Sinclair ZX Spectrum cassette image in PZX format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.pzx)
    _signatures = ((0, b'PZXT'),)


class CSW(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (CSW)',
    id='sinclair-zx-spectrum-csw',
    aliases=_aliases('csw'),
    file_extensions=frozenset({'.csw'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=32),
):
    '''Sinclair ZX Spectrum cassette image in CSW format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.csw)
    _signatures = ((0, _tapes.CSW_MAGIC),)


class SPC(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (SPC)',
    id='sinclair-zx-spectrum-spc',
    aliases=_aliases('spc'),
    file_extensions=frozenset({'.spc'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=4),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('spc'),
):
    '''Sinclair ZX Spectrum cassette image in SPC format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.spc)


class STA(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (STA)',
    id='sinclair-zx-spectrum-sta',
    aliases=_aliases('sta'),
    file_extensions=frozenset({'.sta'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=3),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('sta'),
):
    '''Sinclair ZX Spectrum cassette image in STA format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.sta)


class LTP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (LTP)',
    id='sinclair-zx-spectrum-ltp',
    aliases=_aliases('ltp'),
    file_extensions=frozenset({'.ltp'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=4),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('ltp'),
):
    '''Sinclair ZX Spectrum cassette image in LTP format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.ltp)


class Z80Em(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (Z80Em)',
    id='sinclair-zx-spectrum-z80em-tap',
    aliases=_aliases('z80em-tap'),
    file_extensions=frozenset({'.raw'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=64),
):
    '''Sinclair ZX Spectrum cassette image in Z80Em format.'''

    __slots__ = ()
    _reader = staticmethod(_tapes.z80em)
    _signatures = ((0, _tapes.Z80EM_MAGIC),)


class SNA(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SNA)',
    id='sinclair-zx-spectrum-sna',
    aliases=_aliases('sna'),
    file_extensions=frozenset({'.sna'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=49179, maximum=147487),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum snapshot in SNA format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.sna)


class Z80(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (Z80)',
    id='sinclair-zx-spectrum-z80',
    aliases=_aliases('z80'),
    file_extensions=frozenset({'.z80'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=36),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum snapshot in Z80 format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.z80)


class SZX(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SZX)',
    id='sinclair-zx-spectrum-szx',
    aliases=_aliases('szx'),
    file_extensions=frozenset({'.szx'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=8),
):
    '''Sinclair ZX Spectrum snapshot in SZX format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.szx)
    _signatures = ((0, b'ZXST'),)


class SLT(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Multi-Load Snapshot (SLT)',
    id='sinclair-zx-spectrum-slt',
    aliases=_aliases('slt'),
    file_extensions=frozenset({'.slt', '.z80'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=67),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum multi-load snapshot in SLT format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.slt)


class SP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SP)',
    id='sinclair-zx-spectrum-sp',
    aliases=_aliases('sp'),
    file_extensions=frozenset({'.sp'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=39, maximum=49190),
):
    '''Sinclair ZX Spectrum snapshot in SP format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.sp)
    _signatures = ((0, b'SP'),)


class SNP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SNP)',
    id='sinclair-zx-spectrum-snp',
    aliases=_aliases('snp'),
    file_extensions=frozenset({'.snp'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=49183, maximum=49183),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum snapshot in SNP format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.snp)


class ZXS(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (ZXS)',
    id='sinclair-zx-spectrum-zxs',
    aliases=_aliases('zxs'),
    file_extensions=frozenset({'.zxs'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=20),
):
    '''Sinclair ZX Spectrum snapshot in ZXS format.'''

    __slots__ = ()
    _reader = staticmethod(_snapshots.zxs)
    _signatures = ((8, b'SNAP'),)


FORMATS: Final = (
    SCL,
    TRD,
    MGT,
    IMG,
    OPD,
    D40,
    D80,
    FDI,
    UDI,
    SAD,
    TD0,
    HDF,
    MDR,
    TAP,
    WarajevoTAP,
    TZX,
    PZX,
    CSW,
    SPC,
    STA,
    LTP,
    Z80Em,
    SNA,
    Z80,
    SZX,
    SLT,
    SP,
    SNP,
    ZXS,
)
