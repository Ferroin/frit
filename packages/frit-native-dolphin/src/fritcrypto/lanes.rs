// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: MITNFA

macro_rules! sha_lanes {
    ($name:ident, $feature:literal, $lanes:literal, $vector:ty, $load_words:ident,
     $load:ident, $store:ident, $splat:ident, $add:ident, $xor:ident, $and:ident, $or:ident, $shl:ident, $shr:ident) => {
        #[target_feature(enable = $feature)]
        pub unsafe fn $name(states: &mut [[u32; 5]; $lanes], data: [&[u8]; $lanes], length: usize) {
            // SAFETY: the lane arrays have the width of the vectors and load/store are unaligned.
            // The caller supplies at least length bytes in each lane, with length divisible by 64.
            unsafe {
                let mut state: [$vector; 5] = std::array::from_fn(|i| {
                    let words: [u32; $lanes] = std::array::from_fn(|lane| states[lane][i]);
                    $load(words.as_ptr().cast())
                });
                for offset in (0..length).step_by(64) {
                    let mut words = $load_words(data, offset);
                    let [mut a, mut b, mut c, mut d, mut e] = state;
                    let k1 = $splat(0x5a82_7999);
                    let k2 = $splat(0x6ed9_eba1);
                    let k3 = $splat(0x8f1b_bcdcu32 as _);
                    let k4 = $splat(0xca62_c1d6u32 as _);

                    macro_rules! rotate {
                        ($value:expr, $bits:literal) => {{
                            let value = $value;
                            $or($shl::<$bits>(value), $shr::<{ 32 - $bits }>(value))
                        }};
                    }
                    macro_rules! schedule {
                        ($i:expr) => {{
                            let i = $i;
                            words[i % 16] = rotate!($xor($xor(words[(i + 13) % 16], words[(i + 8) % 16]),
                                $xor(words[(i + 2) % 16], words[i % 16])), 1);
                            words[i % 16]
                        }};
                    }
                    macro_rules! loaded {
                        ($i:expr) => { words[$i] };
                    }
                    macro_rules! choose {
                        ($b:ident, $c:ident, $d:ident) => { $xor($d, $and($b, $xor($c, $d))) };
                    }
                    macro_rules! parity {
                        ($b:ident, $c:ident, $d:ident) => { $xor($xor($b, $c), $d) };
                    }
                    macro_rules! majority {
                        ($b:ident, $c:ident, $d:ident) => { $or($and($b, $c), $and($d, $or($b, $c))) };
                    }
                    macro_rules! round {
                        ($a:ident, $b:ident, $c:ident, $d:ident, $e:ident, $op:ident, $k:ident, $word:expr) => {
                            $e = $add($add($e, rotate!($a, 5)), $add($op!($b, $c, $d), $add($k, $word)));
                            $b = rotate!($b, 30);
                        };
                    }
                    macro_rules! five {
                        ($i:literal, $op:ident, $k:ident, $word:ident) => {
                            round!(a, b, c, d, e, $op, $k, $word!($i));
                            round!(e, a, b, c, d, $op, $k, $word!($i + 1));
                            round!(d, e, a, b, c, $op, $k, $word!($i + 2));
                            round!(c, d, e, a, b, $op, $k, $word!($i + 3));
                            round!(b, c, d, e, a, $op, $k, $word!($i + 4));
                        };
                    }

                    five!(0, choose, k1, loaded);
                    five!(5, choose, k1, loaded);
                    five!(10, choose, k1, loaded);
                    round!(a, b, c, d, e, choose, k1, words[15]);
                    round!(e, a, b, c, d, choose, k1, schedule!(16));
                    round!(d, e, a, b, c, choose, k1, schedule!(17));
                    round!(c, d, e, a, b, choose, k1, schedule!(18));
                    round!(b, c, d, e, a, choose, k1, schedule!(19));
                    five!(20, parity, k2, schedule);
                    five!(25, parity, k2, schedule);
                    five!(30, parity, k2, schedule);
                    five!(35, parity, k2, schedule);
                    five!(40, majority, k3, schedule);
                    five!(45, majority, k3, schedule);
                    five!(50, majority, k3, schedule);
                    five!(55, majority, k3, schedule);
                    five!(60, parity, k4, schedule);
                    five!(65, parity, k4, schedule);
                    five!(70, parity, k4, schedule);
                    five!(75, parity, k4, schedule);

                    for (word, working) in state.iter_mut().zip([a, b, c, d, e]) {
                        *word = $add(*word, working);
                    }
                }
                for (i, value) in state.into_iter().enumerate() {
                    let mut words = [0u32; $lanes];
                    $store(words.as_mut_ptr().cast(), value);
                    for (lane, word) in words.into_iter().enumerate() {
                        states[lane][i] = word;
                    }
                }
            }
        }
    };
}

pub(super) use sha_lanes;
