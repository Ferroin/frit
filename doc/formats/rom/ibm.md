# IBM ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `ibm_pcjr` plugin

### IBM PCjr cartridge dump in JrRipCart JRC format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 512-byte header with `PCjr` signature and 1 to 65,536 bytes of cartridge data
- **File Extensions**: `.jrc`
- **Format ID**: `ibm-pcjr-jrc`
- **Converts From**: None

The header reports the little-endian x86 load segment at offset `0x1CE`. The `data` part contains the cartridge bytes.

[Libretro core documentation](https://docs.libretro.com/library/dosbox_pure/),
[Format documentation](https://github.com/libretro/dosbox-pure/blob/e39497e7c2a32c67c26e6598dd14f6d58c384bfd/src/dos/dos_programs.cpp)
