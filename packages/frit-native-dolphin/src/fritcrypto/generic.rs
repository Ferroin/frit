// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: MITNFA

// The portable AES tables are indexed by key-dependent data. Dolphin uses only public disc keys.
struct Tables {
    forward: [u8; 256],
    inverse: [u8; 256],
    encrypt: [[u32; 256]; 4],
    decrypt: [[u32; 256]; 4],
}

static TABLES: Tables = tables();

const fn times2(value: u8) -> u8 {
    (value << 1) ^ if value & 0x80 != 0 { 0x1b } else { 0 }
}

const fn mul(mut a: u8, mut b: u8) -> u8 {
    let mut out = 0;
    while b != 0 {
        if b & 1 != 0 {
            out ^= a;
        }
        a = times2(a);
        b >>= 1;
    }
    out
}

const fn tables() -> Tables {
    let mut tables = Tables {
        forward: [0; 256],
        inverse: [0; 256],
        encrypt: [[0; 256]; 4],
        decrypt: [[0; 256]; 4],
    };
    let (mut p, mut q) = (1u8, 1u8);
    // Iterate the nonzero elements of GF(2^8) and their inverses.
    loop {
        p ^= times2(p);
        q ^= q << 1;
        q ^= q << 2;
        q ^= q << 4;
        if q & 0x80 != 0 {
            q ^= 9;
        }
        tables.forward[p as usize] =
            q ^ q.rotate_left(1) ^ q.rotate_left(2) ^ q.rotate_left(3) ^ q.rotate_left(4) ^ 0x63;
        if p == 1 {
            break;
        }
    }
    tables.forward[0] = 0x63;
    let mut i = 0;
    while i < 256 {
        tables.inverse[tables.forward[i] as usize] = i as u8;
        i += 1;
    }
    i = 0;
    while i < 256 {
        let s = tables.forward[i];
        let t = tables.inverse[i];
        let forward = u32::from_le_bytes([times2(s), s, s, mul(s, 3)]);
        let backward = u32::from_le_bytes([mul(t, 14), mul(t, 9), mul(t, 13), mul(t, 11)]);
        let mut j = 0;
        while j < 4 {
            tables.encrypt[j][i] = forward.rotate_left(8 * j as u32);
            tables.decrypt[j][i] = backward.rotate_left(8 * j as u32);
            j += 1;
        }
        i += 1;
    }
    tables
}

fn load_block(block: &[u8; 16]) -> [u32; 4] {
    let (words, _) = block.as_chunks::<4>();
    std::array::from_fn(|i| u32::from_le_bytes(words[i]))
}

pub fn expand(key: &[u8; 16], encrypt: bool) -> [[u32; 4]; 11] {
    let mut keys = [[0; 4]; 11];
    keys[0] = load_block(key);
    let mut constant = 1;
    for round in 1..11 {
        let prev = keys[round - 1];
        let sub = prev[3]
            .rotate_right(8)
            .to_le_bytes()
            .map(|byte| TABLES.forward[byte as usize]);
        keys[round][0] = prev[0] ^ u32::from_le_bytes(sub) ^ u32::from(constant);
        let mut word = keys[round][0];
        for (key, &previous) in keys[round][1..].iter_mut().zip(&prev[1..]) {
            word ^= previous;
            *key = word;
        }
        constant = times2(constant);
    }
    if !encrypt {
        keys.reverse();
        // InvMixColumns with the inverse S-box cancelled by the forward S-box.
        for round in &mut keys[1..10] {
            for word in round {
                let indices = word
                    .to_le_bytes()
                    .map(|byte| TABLES.forward[byte as usize] as usize);
                *word = (0..4).fold(0, |sum, j| sum ^ TABLES.decrypt[j][indices[j]]);
            }
        }
    }
    keys
}

fn block<const ENCRYPT: bool>(keys: &[[u32; 4]; 11], input: [u32; 4]) -> [u32; 4] {
    let (table, sbox, shift) = if ENCRYPT {
        (&TABLES.encrypt, &TABLES.forward, 1)
    } else {
        (&TABLES.decrypt, &TABLES.inverse, 3)
    };
    let mut state: [u32; 4] = std::array::from_fn(|i| input[i] ^ keys[0][i]);
    for round in &keys[1..10] {
        let bytes = state.map(u32::to_le_bytes);
        state = std::array::from_fn(|i| {
            (0..4).fold(round[i], |word, j| {
                word ^ table[j][bytes[(i + j * shift) % 4][j] as usize]
            })
        });
    }
    let bytes = state.map(u32::to_le_bytes);
    std::array::from_fn(|i| {
        let column = std::array::from_fn(|j| sbox[bytes[(i + j * shift) % 4][j] as usize]);
        u32::from_le_bytes(column) ^ keys[10][i]
    })
}

pub fn cbc<const ENCRYPT: bool>(
    keys: &[[u32; 4]; 11],
    iv: &[u8; 16],
    input: &[u8],
    output: &mut [u8],
) {
    let mut previous = load_block(iv);
    for (input, output) in input
        .as_chunks::<16>()
        .0
        .iter()
        .zip(output.as_chunks_mut::<16>().0)
    {
        let input = load_block(input);
        let result = if ENCRYPT {
            previous = block::<true>(keys, std::array::from_fn(|j| input[j] ^ previous[j]));
            previous
        } else {
            let state = block::<false>(keys, input);
            let plain = std::array::from_fn(|j| state[j] ^ previous[j]);
            previous = input;
            plain
        };
        for (word, bytes) in result
            .into_iter()
            .zip(output.as_chunks_mut::<4>().0.iter_mut())
        {
            bytes.copy_from_slice(&word.to_le_bytes());
        }
    }
}

pub fn sha1_blocks(state: &mut [u32; 5], data: &[u8]) {
    for block in data.as_chunks::<64>().0 {
        let mut words = [0u32; 16];
        for (word, bytes) in words.iter_mut().zip(block.as_chunks::<4>().0) {
            *word = u32::from_be_bytes(*bytes);
        }
        let [mut a, mut b, mut c, mut d, mut e] = *state;
        for round in 0..80 {
            let (f, k) = match round {
                0..20 => (d ^ (b & (c ^ d)), 0x5a82_7999),
                20..40 => (b ^ c ^ d, 0x6ed9_eba1),
                40..60 => ((b & c) | (d & (b | c)), 0x8f1b_bcdc),
                _ => (b ^ c ^ d, 0xca62_c1d6),
            };
            let i = round % 16;
            if round >= 16 {
                words[i] =
                    (words[(i + 13) % 16] ^ words[(i + 8) % 16] ^ words[(i + 2) % 16] ^ words[i])
                        .rotate_left(1);
            }
            let next = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(words[i]);
            (a, b, c, d, e) = (next, a, b.rotate_left(30), c, d);
        }
        for (word, value) in state.iter_mut().zip([a, b, c, d, e]) {
            *word = word.wrapping_add(value);
        }
    }
}
