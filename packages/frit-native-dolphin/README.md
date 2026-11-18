# frit-native-dolphin

Optional native helpers for Dolphin disc image formats. The package
currently decodes RVZ packed data and reconstructs encrypted Wii sectors.

Wii reconstruction links a vendored copy of wolfCrypt. The x86-64 and Arm64
wheels enable wolfCrypt's runtime-selected AES instructions and retain the
portable AES path for processors without those instructions. SHA-1 uses
wolfCrypt's portable implementation.
