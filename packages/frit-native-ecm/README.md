# frit-native-ecm

`frit-native-ecm` accelerates reading Error Code Modeler (ECM) v1 disc images.
Install `frit-core[ecm]` to enable native CD sector reconstruction and checksum
calculation in FRIT. The reader can also perform both operations in Python.

The Rust extension supports GIL-enabled and free-threaded CPython 3.15 and
later. PyO3 currently limits imports to the main interpreter.
