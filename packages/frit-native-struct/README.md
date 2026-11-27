# frit-native-struct

Install `frit-core[struct]` to accelerate byte permutations, BEATS integer
decoding, and compound field packing and unpacking. FRIT can also use its
Python codecs when the extension is unavailable.

The Rust extension supports GIL-enabled and free-threaded CPython 3.15 and
later. PyO3 currently limits imports to the main interpreter.
