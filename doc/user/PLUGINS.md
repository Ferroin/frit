# FRIT plugins

FRIT uses plugins to provide ROM, patch, container, and DAT formats, filename parsers, and the databases FRIT manages
itself, including the built-in implementations. Third-party packages can provide plugins to add formats, filename parsing
mechanisms, or databases. Any plugin, built-in or not, can be configured or disabled.

## Plugin modules and plugins

Plugins are grouped into plugin modules, which are Python modules identified by their absolute module name, such as
`frit.core.formats`. Each plugin module provides one or more plugins, each identified within that module by a plugin ID,
such as `nintendo_nes`.

Plugin modules are found in two ways:

- Modules listed in the [`plugins` configuration section](CONFIG.md#plugins) are loaded when a frontend starts. If one
  of them cannot be loaded, the frontend exits with a configuration error.
- Installed packages can advertise plugin modules, which are loaded automatically unless they are disabled in the
  configuration. If one of them cannot be loaded, a warning is logged and FRIT continues without it.

Some plugins depend on other plugins, which are loaded before them and cause them to be unloaded if they are unloaded or
disabled. A plugin may also decide that it is unavailable, for example because an optional dependency is not installed,
in which case it is skipped.

File formats provided by plugins can be used anywhere file format IDs are accepted, and are listed by the format list
commands and tools of each frontend along with the built-in formats. Filename parsers supply the `filename` information
reported for ROMs and are selected separately from file formats. For a given file and set of successfully loaded
plugins with the same configuration, the set of matching file formats is independent of plugin load order. When
inspecting a container whose best matches also tie on priority, FRIT opens it using the lexically first format ID. DAT
files that FRIT loads without being given a format, such as those used to match ROMs, are read the same way.

## Configuring plugins

How plugins are selected and configured, and the options of the built-in plugins, are described under
[`plugins`](CONFIG.md#plugins) in the configuration documentation. Options that a plugin accepts are defined by that
plugin, and options that leave part of its functionality unavailable when they are omitted are reported as its
requirements.

## Databases

Database plugins let FRIT keep its own copy of a ROM database, so that you do not need to find DAT files for it
yourself. Each database has an ID, which selects it, and its files are kept in a directory named after that ID in the
[state directory](CONFIG.md#state-dir). FRIT fetches the files of a database, or uses a copy found on your system, and
parses them so that ROMs can be matched against them quickly.

See the [database catalog](../databases/README.md) for the supported databases and their details, and
[Database options](CONFIG.md#database-options) for how database plugins are configured.

The [MCP server](mcp/README.md) applies changes to the `plugins` section when it
[reloads its configuration](CONFIG.md#reloading), loading, unloading, and reloading plugins as needed. The
[CLI](cli/README.md) loads plugins each time it runs.

## Built-in plugins

FRIT's built-in formats and managed databases are provided by the following plugin modules, which are loaded by default
and can be configured or disabled like any other plugin module.

| Plugin module | Package | Provides | Plugin IDs |
|---------------|---------|----------|------------|
| `frit.core.formats` | `frit-core` | ROM formats | One per platform module, named `<manufacturer>_<module>`; listed below |
| `frit.core.file.patch` | `frit-core` | Patch formats | `aps`, `bps`, `bsdiff`, `ips`, `pmsr`, `ppf`, `rup`, `ups`, `vcdiff`, `xdelta1` |
| `frit.core.file.container` | `frit-core` | Container formats | `arj`, `bzip2`, `cab`, `gzip`, `lha`, `rar`, `seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd` |
| `frit.core.file.naming` | `frit-core` | Filename parsing | `nointro`, `redump`, `tosec` |
| `frit.core.dat.formats` | `frit-core` | DAT | `ares_bml`, `bizhawk_gamedb`, `clrmamepro`, `doscenter`, `fdat`, `libretro_rdb`, `logiqx`, `mame_listxml`, `openmsx`, `ra_json`, `smdb` |
| `frit.core.dat.databases` | `frit-core` | Managed databases | [`bizhawk`](../databases/bizhawk.md#bizhawk-game-database), [`fbneo`](../databases/fbneo.md#finalburn-neo-database), [`libretro`](../databases/libretro.md#libretro-database), [`lost_level_archive`](../databases/lost_level_archive.md#lost-level-archive-database), [`mame`](../databases/mame.md#mame-database), [`nointro`](../databases/nointro.md#no-intro-database), [`redump`](../databases/redump.md#redump-database), [`retroachievements`](../databases/retroachievements.md#retroachievements-database), [`tosec`](../databases/tosec.md#tosec-database) |

The `frit-dat-cache-v0` format used by the DAT cache is not provided by a plugin and cannot be disabled.

The plugins of `frit.core.formats` are:

| Manufacturer | Plugin IDs |
|--------------|------------|
| 3DO | `threedo_threedo` |
| Amstrad | `amstrad_cpc`, `amstrad_gx4000` |
| Apple | `apple_apple2`, `apple_macos` |
| Arcade | `arcade_arcade` |
| Arduboy | `arduboy_arduboy` |
| Atari | `atari_a2600`, `atari_a5200`, `atari_a7800`, `atari_a8bit`, `atari_jaguar`, `atari_jaguarcd`, `atari_lynx`, `atari_st` |
| Bandai | `bandai_sufami_turbo`, `bandai_wonderswan` |
| BizHawk | `bizhawk_multidisk` |
| BytePusher | `bytepusher_bytepusher` |
| ChaiLove | `chailove_chailove` |
| CHIP-8 / S-CHIP / XO-CHIP | `chip8_chip8` |
| Coleco | `coleco_colecovision` |
| Commodore | `commodore_amiga`, `commodore_c128`, `commodore_c64`, `commodore_cbm2`, `commodore_cbm8bit`, `commodore_plus4`, `commodore_vic20` |
| DOOM | `doom_doom` |
| DOSBox | `dosbox_pure` |
| Elektor | `elektor_tvgc` |
| Emerson | `emerson_arcadia2001` |
| Fairchild | `fairchild_channel_f` |
| Fujitsu | `fujitsu_fmtowns` |
| GCE | `gce_vectrex` |
| Generic COFF executables | `fallback_coff` |
| Generic CSW cassette images | `fallback_csw` |
| Generic D88 floppy disk images | `fallback_d88` |
| Generic disc images | `fallback_disc` |
| Generic DSK and extended DSK floppy disk images | `fallback_dsk` |
| Generic ELF executables | `fallback_elf` |
| Generic HxC MFM floppy disk images | `fallback_mfm` |
| Generic Portable Sound Format | `fallback_psf` |
| Generic TeleDisk (TD0) floppy disk images | `fallback_td0` |
| Generic TZX tape dumps | `fallback_tzx` |
| Generic VOC audio files | `fallback_voc` |
| Generic WAV audio files | `fallback_wav` |
| Handheld electronic games | `madrigal_mgw` |
| IBM | `ibm_pc`, `ibm_pcjr` |
| Interton | `interton_vc4000` |
| Java ME | `j2me_midp` |
| LowRes NX | `lowresnx_lowresnx` |
| Lutro | `lutro_lutro` |
| Magnavox | `magnavox_odyssey2` |
| Mattel | `mattel_intellicart`, `mattel_intellivision` |
| Media formats | `media_bd`, `media_cd`, `media_dvd`, `media_m3u`, `media_sacd`, `media_umd` |
| Microsoft | `microsoft_dos`, `microsoft_msx`, `microsoft_windows`, `microsoft_xbox` |
| NEC | `nec_pc88`, `nec_pce`, `nec_pcecd`, `nec_pcfx` |
| Nintendo | `nintendo_ds`, `nintendo_fds`, `nintendo_gameboy`, `nintendo_gamecube`, `nintendo_gba`, `nintendo_n3ds`, `nintendo_n64`, `nintendo_nes`, `nintendo_pokemon_mini`, `nintendo_satellaview`, `nintendo_snes`, `nintendo_virtual_boy`, `nintendo_wii` |
| Palm OS | `palm_palmos` |
| Philips | `philips_cdi` |
| PICO-8 | `pico8_pico8` |
| Sega | `sega_dreamcast`, `sega_mcd`, `sega_md`, `sega_saturn`, `sega_sg1k`, `sega_sms` |
| SNK | `snk_neocd`, `snk_neosd`, `snk_ngp` |
| Sony | `sony_ps1`, `sony_ps2`, `sony_psp` |
| TIC-80 | `tic80_tic80` |
| Uzebox | `uzebox_uzebox` |
| Vircon32 | `vircon32_vircon32` |
| VM Labs | `vmlabs_nuon` |
| Unrecognized file | `fallback_raw` |
| WASM-4 | `wasm4_wasm4` |
| Watara | `watara_supervision` |
| Welback | `welback_megaduck` |

See the [format catalog](../formats/README.md) for the formats themselves and the
[database catalog](../databases/README.md) for the managed databases.

## Writing plugins

Developers who want to provide their own plugins should see the [plugin development guide](../PLUGIN_DEVELOPMENT.md).
