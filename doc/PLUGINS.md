# FRIT plugins

FRIT uses plugins to provide ROM, patch, container, and DAT formats, as well as filename parsers, including the built-in
implementations. Third-party packages can provide plugins to add formats or filename parsing mechanisms. Any plugin,
built-in or not, can be configured or disabled.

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
reported for ROMs and are selected separately from file formats.

## Configuring plugins

The [`plugins` configuration section](CONFIG.md#plugins) selects which plugin modules and plugins are loaded and
supplies the configuration of each plugin. A whole module or an individual plugin can be disabled, and unlisted plugins
of a loaded module are loaded without configuration. The options a plugin accepts are defined by that plugin.

Every plugin that provides formats, including all of the built-in ones, accepts a `priorities` option that changes the
[autodetection priorities](CONFIG.md#format-priorities) of its formats.

The built-in `nintendo_wii` plugin also manages the [Wii common keys](CONFIG.md#wii-common-key), including their load,
unload, and reload lifecycle, and both `nintendo_gamecube` and `nintendo_wii` accept
[RVZ conversion options](CONFIG.md#rvz-conversion-options).

The [MCP server](mcp/README.md) applies changes to the `plugins` section when it
[reloads its configuration](CONFIG.md#reloading), loading, unloading, and reloading plugins as needed. The
[CLI](cli/README.md) loads plugins each time it runs.

## Built-in plugins

FRIT's built-in formats are provided by the following plugin modules, which are loaded by default and can be configured
or disabled like any other plugin module.

| Plugin module | Package | Formats | Plugin IDs |
|---------------|---------|---------|------------|
| `frit.core.formats` | `frit-core` | ROM | One per platform module, named `<manufacturer>_<module>`; listed below |
| `frit.core.file.patch` | `frit-core` | Patch | `aps`, `bps`, `bsdiff`, `ips`, `pmsr`, `ppf`, `rup`, `ups`, `vcdiff`, `xdelta1` |
| `frit.core.file.container` | `frit-core` | Container | `bzip2`, `gzip`, `lha`, `rar`, `seven_zip`, `tar`, `xz`, `zip`, `zstd` |
| `frit.core.file.naming` | `frit-core` | Filename parsing | `nointro`, `redump`, `tosec` |
| `frit.dat.formats` | `frit-dat` | DAT | `ares_bml`, `clrmamepro`, `libretro_rdb`, `logiqx`, `ra_json`, `smdb` |

The `frit.dat.formats` module is only available when `frit-dat` is installed, and its `libretro_rdb` plugin is
unavailable unless the `msgpack` package from the `libretro` extra is installed. The `frit-dat-cache-v0` format used by
the DAT cache is not provided by a plugin and cannot be disabled.

The plugins of `frit.core.formats` are:

| Manufacturer | Plugin IDs |
|--------------|------------|
| 3DO | `threedo_threedo` |
| Amstrad | `amstrad_cpc` |
| Apple | `apple_apple2` |
| Arcade | `arcade_arcade` |
| Arduboy | `arduboy_arduboy` |
| Atari | `atari_a2600`, `atari_a5200`, `atari_a7800`, `atari_jaguar`, `atari_jaguarcd`, `atari_lynx` |
| Bandai | `bandai_sufami_turbo`, `bandai_wonderswan` |
| BizHawk | `bizhawk_multidisk` |
| ChaiLove | `chailove_chailove` |
| CHIP-8 / S-CHIP / XO-CHIP | `chip8_chip8` |
| Coleco | `coleco_colecovision` |
| DOOM | `doom_doom` |
| Elektor | `elektor_tvgc` |
| Emerson | `emerson_arcadia2001` |
| Fairchild | `fairchild_channel_f` |
| Fujitsu | `fujitsu_fmtowns` |
| GCE | `gce_vectrex` |
| Generic disc images | `fallback_disc` |
| Generic Portable Sound Format | `fallback_psf` |
| Handheld electronic games | `madrigal_mgw` |
| Interton | `interton_vc4000` |
| Java ME | `j2me_midp` |
| LowRes NX | `lowresnx_lowresnx` |
| Lutro | `lutro_lutro` |
| Magnavox | `magnavox_odyssey2` |
| Mattel | `mattel_intellicart`, `mattel_intellivision` |
| Media formats | `media_bd`, `media_cd`, `media_dvd`, `media_m3u`, `media_sacd`, `media_umd` |
| Microsoft | `microsoft_msx`, `microsoft_xbox` |
| NEC | `nec_pc88`, `nec_pce`, `nec_pcecd`, `nec_pcfx` |
| Nintendo | `nintendo_ds`, `nintendo_fds`, `nintendo_gameboy`, `nintendo_gamecube`, `nintendo_gba`, `nintendo_n64`, `nintendo_nes`, `nintendo_pokemon_mini`, `nintendo_satellaview`, `nintendo_snes`, `nintendo_virtual_boy`, `nintendo_wii` |
| Palm OS | `palm_palmos` |
| PICO-8 | `pico8_pico8` |
| Sega | `sega_dreamcast`, `sega_mcd`, `sega_md`, `sega_saturn`, `sega_sg1k`, `sega_sms` |
| SNK | `snk_neocd`, `snk_neosd`, `snk_ngp` |
| Sony | `sony_ps1`, `sony_ps2`, `sony_psp` |
| TIC-80 | `tic80_tic80` |
| Uzebox | `uzebox_uzebox` |
| Vircon32 | `vircon32_vircon32` |
| WASM-4 | `wasm4_wasm4` |
| Watara | `watara_supervision` |
| Welback | `welback_megaduck` |

See the [format catalog](formats/README.md) for the formats themselves.

## Writing plugins

Plugin modules are ordinary Python modules that define a `FRIT_PLUGINS` mapping of plugin IDs to plugin classes, along
with `FRIT_PLUGIN_API_VERSION`, `FRIT_PLUGIN_MODULE_NAME`, and `FRIT_PLUGIN_VERSION`. Packages advertise plugin modules
with entry points in the `frit.plugins` group, whose values are module names:

```toml
[project.entry-points."frit.plugins"]
my-plugins = "my_package.frit_plugins"
```

The plugin API itself is documented in the docstrings of `frit.core.plugin`. Plugins that accept configuration declare
it as a dataclass, and should describe each of its fields for users with the `doc` argument of `dataclasses.field()`,
which `frit config edit menu` shows when the plugin is configured. Filename parser classes, their parsing hooks, and
their registry are documented in `frit.core.file.naming`. Naming plugins use `PluginKind.NAMING`; parser modules list
their `NameInfo` subclasses in `FORMATS` tuples for use with `FormatPlugin`. Parsers can use a regular expression or
implement their own parsing mechanism. Importing a parser does not register it; plugins register parsers when loaded,
and their registrations are removed on unloading or a failed load.
