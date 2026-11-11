# WASM-4 ROM Formats

## WASM-4 game dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: File header
- **File Extensions**: `.wasm`
- **Format ID**: `wasm4-wasm4`

Header detection requires the preamble of a WebAssembly module in version 1 of the binary format, and requires the module to import its
memory from the console, which tells cartridges apart from other WebAssembly modules. ROMs must be no more than 64 kiB in size. Filename
structure, the callbacks that the cartridge exports, and the console functions that it imports are parsed.
