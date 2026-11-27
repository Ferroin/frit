# frit-native-7z

The `frit.native.7z` extension reads and writes 7-Zip archives through
the official [7-Zip archive engine](https://github.com/ip7z/7zip). It also
reads ARJ, Microsoft CAB, and XAR archives. The extension links the engine statically and is installed by `frit-core[7z]`.

The Python package name begins with a digit, so use
`importlib.import_module('frit.native.7z')` to access the binding.
The source distribution includes the engine and build files needed to
rebuild the extension.

Use `open_source()` for a single archive or its first numbered volume.
`members()` lists metadata in archive order, and `extract()` writes selected
members by index. `write()` takes file streams and 7-Zip handler properties,
with optional encryption and a self-extracting module.

Pass `archive_type='arj'`, `archive_type='cab'`, or `archive_type='xar'` to
`members()` and `extract()` to use those archive readers.
