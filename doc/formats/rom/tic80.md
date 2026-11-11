# TIC-80 ROM Formats

## TIC-80 cartridge

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.tic`
- **Format ID**: `tic80-tic80`

Heuristic detection checks that the file consists of a sequence of chunks of defined types that ends exactly at the end of the file, and
that one of the chunks holds a program. Only filename structure is parsed. Cartridges in PNG format and projects in text formats are not
supported.
