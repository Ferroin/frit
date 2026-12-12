# Arduboy ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `arduboy_arduboy` plugin

### Arduboy program in Intel HEX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.hex`
- **Format ID**: `arduboy-arduboy-hex`
- **Converts From**: None

Heuristic detection checks that the file is valid Intel HEX that holds a program which fits the 32 kiB of flash memory
of the ATmega32U4 and starts with its interrupt vector table, and that the program does not use the flash memory chip of
the Arduboy FX. Programs for other devices built around the same microcontroller cannot be told apart from Arduboy
programs. Files must be no more than 256 kiB in size. Only filename structure is parsed.

### Arduboy game package

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.arduboy`
- **Format ID**: `arduboy-arduboy-package`
- **Converts From**: None

Packages are ZIP archives. Header detection requires the archive to hold a file named `info.json` that lists at least
one program, and requires none of the listed programs to name data for the flash memory chip of the Arduboy FX. Packages
must be no more than 64 MiB in size. Filename structure and the schema version, title, author, version, date, programs,
and devices given by `info.json` are parsed, and the programs and flash memory data that it names are validated to be
present in the archive.

### Arduboy FX program in Intel HEX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.hex` program and separate flash data (commonly `.bin`).
- **File Naming**: FRIT imposes no naming rule on the separate flash data.
- **ROM Selection**: Supply the `.hex` path. FRIT reads the program alone.
- **Format ID**: `arduboy-arduboy-fx-hex`
- **Converts From**: None

Detected and limited in the same way as [Arduboy programs](#arduboy-program-in-intel-hex-format), except that the
program must use the flash memory chip: either it repeatedly clears and sets one of the pins that select the chip on the
Arduboy FX, the Arduboy Mini, or development kits, or a tool has recorded the location of its data in the program. The
data that the program reads from the chip is kept in a separate file, which is not supported on its own.

### Arduboy FX game package

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: File header
- **File Extensions**: `.arduboy`
- **Format ID**: `arduboy-arduboy-fx-package`
- **Converts From**: None

Detected, limited, and parsed in the same way as [Arduboy game packages](#arduboy-game-package), except that at least
one of the listed programs must name data or saved data for the flash memory chip.

### Arduboy FX flash cart image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `arduboy-arduboy-fx-flashcart`
- **Converts From**: None

A flash cart image holds the contents of the flash memory chip, which is a whole collection of games and not a single
one. Header detection requires the `ARDUBOY` marker at the start of the header of the first slot. Images must be an
exact multiple of 256 bytes no more than 16 MiB in size. Filename structure, the number of games and categories, and the
titles of the games are parsed, and the chain of slots is validated to be intact.
