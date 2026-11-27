# frit-native-dolphin

Optional Rust helpers for Dolphin disc images. The package packs and unpacks
RVZ data, decodes WIA PURGE data, reconstructs and deconstructs Wii hash
groups, and decrypts Wii sectors and NFS blocks.

The same wheel supports regular and free-threaded CPython 3.15 and later,
including isolated subinterpreters. Codec work runs with the thread detached
from Python.

The Rust port of fritcrypto provides SHA-1 and AES-128-CBC. Its portable AES
implementation uses data-dependent lookup tables and is intended for public
disc keys. It selects the fastest implementation it supports for the
processor at runtime. The hardware acceleration paths target x86 and
64-bit Arm. Use `crypto_implementations()` to see the active backends. Set
`FRIT_NATIVE_CRYPTO_DISABLE` to a comma-separated list of backend names
before starting Python to disable specific backends.
